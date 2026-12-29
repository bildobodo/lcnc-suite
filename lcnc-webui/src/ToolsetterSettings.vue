<script setup lang="ts">
import { ref, shallowRef, computed, onBeforeUnmount, onMounted, watch } from "vue";
import { fmtClock, fmtNum } from "./format";
import FormField from "./FormField.vue";
import { TS_POSITION_FIELDS, TS_PROBE_FIELDS, TS_OPTION_FIELDS, TS_OFFSET_FIELDS, TS_FINDER_FIELDS, unitText } from "./probeFields";
import { usePermissions, useFire } from "./permissions";
import {
  saveToolsetterDefaults, savedSection, serverSettingsReady,
  loadProbeDefaults, confirmedSection, settingsVersion, TOOLSETTER_FALLBACK, type ToolsetterDefaults,
} from "./defaults";
import { localShown, registerShown } from "./confirmedSaves";
import { fieldStates } from "./fieldState";
import { confirmedToolsetter, toolsetterVarMap, TOOLSETTER_REQUIRED } from "./toolsetterVars";
import { fetchG30 } from "./lcncApi";
import { noteG30Confirmed } from "./g30Shared";
import { status, viewerInit, request, awaitReply, connected } from "./lcncWs";
import { TOOLSETTER_PARAMS_HELP, toolsetterMachineState, toolsetterMachineText } from "./toolsetterState";
import { useAxes, DEFAULT_AXES } from "./useAxes";
import {
  afterSave, alsoEnded, axisDiffers, captureDraft, contextChanged, endedText, enterAxis, entryFell, followContext, followStored,
  movedBy, replyApplies, sameG30, savePayload, shownG30,
  type G30Context, type G30Draft, type G30Ended, type G30Moves, type G30Shown, type G30Ticket, type G30Values,
} from "./g30Form";
import MachineInput from "./MachineInput.vue";
import MachineToggle from "./MachineToggle.vue";
import MachineRadio from "./MachineRadio.vue";
import MachineBtn from "./MachineBtn.vue";
import HelpIcon from "./HelpIcon.vue";

const props = defineProps<{
  /** The machine's linear unit — the unit of every length and feed field. */
  linearUnit: string;
}>();

const emit = defineEmits<{
  (e: "resetSection", section: string): void;
}>();

const can = usePermissions();
const fire = useFire();

const OFFSET_DIR_LABELS: Record<number, string> = { 0: "X-", 1: "X+", 2: "Y-", 3: "Y+" };
const BRAKE_LABELS: Record<number, string> = { 0: "None", 1: "M00", 2: "M01" };

const probeTool = computed(() => { void settingsVersion.value; return loadProbeDefaults().probeTool; });

// ─── Toolsetter params ─────────────────────
// A field the operator never set is EMPTY, not the fallback's 0 (Codex R15
// B1): a required field (TOOLSETTER_REQUIRED) shows blank until entered;
// an option shows its default (off). A change saves THAT field onto what
// was saved — never the whole form, whose unset fields would become saved
// zeros. The values go to the machine only once the SERVER holds a set-up
// section (confirmedToolsetter), and the form says what is missing.
type TsKey = keyof ToolsetterDefaults;
type RequiredKey = (typeof TOOLSETTER_REQUIRED)[number];
/** Required fields may be unset (null, shown empty); options always hold a value. */
type TsForm = { [K in TsKey]: K extends RequiredKey ? number | null : number };
const TS_KEYS = Object.keys(TOOLSETTER_FALLBACK) as TsKey[];
const REQUIRED = new Set<string>(TOOLSETTER_REQUIRED);
const tsParams = ref<TsForm>({ ...TOOLSETTER_FALLBACK });

function savedToolsetter(): Record<string, unknown> {
  const s = savedSection("toolsetter");
  return s && typeof s === "object" ? { ...(s as Record<string, unknown>) } : {};
}

function loadTsParams() {
  const saved = savedToolsetter();
  for (const k of TS_KEYS) {
    const v = saved[k];
    (tsParams.value as Record<TsKey, number | null>)[k] = typeof v === "number" && Number.isFinite(v) ? v
      : REQUIRED.has(k) ? null : TOOLSETTER_FALLBACK[k];
  }
}

/** Each field against what the server holds (W1, level 2). A required field
 *  nobody set is empty on both sides: neutral. */
const tsStates = computed(() => {
  void settingsVersion.value;
  const held = confirmedSection("toolsetter") as Record<string, unknown> | undefined;
  return fieldStates("toolsetter", tsParams.value,
    Object.fromEntries(TS_KEYS.map(k => [k, held?.[k] ?? (REQUIRED.has(k) ? null : TOOLSETTER_FALLBACK[k])])));
});

const pushError = ref<string | null>(null);

function saveTsParams(key: TsKey) {
  const v = tsParams.value[key];
  if (typeof v !== "number" || !Number.isFinite(v)) return;
  saveToolsetterDefaults({ [key]: v }, pushSaved);
}

// What the interpreter holds (P2, Codex R308–R309 FI308-04): the server's
// confirmed section against the gateway's booking — never a reply or this
// component's memory (a late reply, a reconnect, a reopened form).
const toolsetterBooking = computed(() => status.value?.toolsetter_booking);
const machineState = computed(() => toolsetterMachineState(confirmedToolsetter(), toolsetterBooking.value));
const machineText = computed(() => toolsetterMachineText(machineState.value));

/** Once after an entry of this form that is saved and that the server shows
 *  (confirmedSaves.ts) — never for another writer's save or a refused one. */
async function pushSaved() {
  const setup = confirmedToolsetter();
  // A convenience: the next program start or measurement applies the
  // section anyway (the gateway's sync). Only set up, ready and not already
  // in the machine; the machine line says what came of it.
  if (!setup.ok || !can.value.ready || machineState.value.kind === "confirmed") return;
  // ONE path for set_params (issue #31): the probe panel fires it, so the
  // push does too — the gate re-check and the busy latch, then ITS reply.
  const id = fire({ cmd: "set_params", sets: { toolsetter: toolsetterVarMap(setup.values) } }, "ready");
  if (id === null) { pushError.value = "Not sent now — the next start applies the values"; return; }
  const reply = await awaitReply(id);
  pushError.value = !reply ? "No reply — the machine line shows what came of it"
    : reply.ok === false ? `Not taken by the machine — ${reply.error ?? "refused"}` : null;
}
watch(() => machineState.value.kind, k => { if (k === "confirmed") pushError.value = null; });

const LABELS = new Map([...TS_POSITION_FIELDS, ...TS_PROBE_FIELDS, ...TS_OPTION_FIELDS, ...TS_OFFSET_FIELDS, ...TS_FINDER_FIELDS]
  .map(f => [f.key as string, f.label]));
const setupNote = computed(() => {
  const s = confirmedToolsetter();
  if (s.ok || !serverSettingsReady.value) return null;
  const names = (keys: string[]) => keys.map(k => LABELS.get(k) ?? k).join(", ");
  return s.missing.length ? `Not set up — enter ${names(s.missing)}. Until then Measure Current and Unload (M600) stay off, and nothing is written to the LinuxCNC parameters.`
    : `Check ${names(s.invalid)} — Measure Current and Unload (M600) stay off, and nothing is written to the LinuxCNC parameters.`;
});

// ─── Toolsetter boolean wrappers (0/1 ↔ boolean) ───
const tsUseToolTable = computed({ get: () => tsParams.value.useToolTable === 1, set: (v: boolean) => { tsParams.value.useToolTable = v ? 1 : 0; saveTsParams("useToolTable"); } });
const tsGoBackToStart = computed({ get: () => tsParams.value.goBackToStart === 1, set: (v: boolean) => { tsParams.value.goBackToStart = v ? 1 : 0; saveTsParams("goBackToStart"); } });
const tsDisablePrePos = computed({ get: () => tsParams.value.disablePrePos === 1, set: (v: boolean) => { tsParams.value.disablePrePos = v ? 1 : 0; saveTsParams("disablePrePos"); } });
const tsLastTry = computed({ get: () => tsParams.value.lastTry === 1, set: (v: boolean) => { tsParams.value.lastTry = v ? 1 : 0; saveTsParams("lastTry"); } });

// ─── G30 tool change position (operator P4, Codex R21–R24) ───
// Every configured axis, in the DRO's order. The entries are a DRAFT per axis
// (g30Form.ts, package 5b): an untouched axis shows and follows the stored
// state, and Save writes only the draft's axes; "Use Current Position" fills
// it from the machine's commanded position (what G30.1 stores). Only Save
// writes — one gateway command that confirms from a fresh parameter file.
// Nothing here claims a value LinuxCNC did not show: the stored line says
// whether it is CONFIRMED or as of the last synch, and a missing value is
// "—", never 0.
const { entries: g30Axes } = useAxes(computed(() => [...(viewerInit.value?.axes ?? DEFAULT_AXES)]));
const g30Letters = computed(() => g30Axes.value.map(a => a.letter));
const g30Stored = ref<G30Values>({});
const g30StoredState = ref<"unknown" | "file" | "confirmed" | "unconfirmed">("unknown");
const g30StoredAt = ref<number | null>(null);
const g30Draft = shallowRef<G30Draft | null>(null);
/** An entry that ended unsaved, named until the next entry, capture or
 *  Discard — a hint, no draft. */
const g30Ended = shallowRef<G30Ended | null>(null);
// Which G30 request is out (P4-6, Codex MT433-03): Discard waits for a SENT
// save — the controller's write is no draft a local reset can take back —
// and stays open while a capture or a read is out.
const g30Op = ref<null | "read" | "capture" | "save">(null);
const g30Busy = computed(() => g30Op.value !== null);
const g30Note = ref<{ kind: "ok" | "warn" | "error"; text: string } | null>(null);

// The status frame carries the machine's fields under `data`.
const kinsType = computed<number | null>(() => (status.value?.data as Record<string, any> | undefined)?.kins_type ?? null);
// A reconnect may be another LinuxCNC instance: its epoch is part of the context.
const connEpoch = ref(0);
watch(connected, c => { if (c) connEpoch.value++; });
const g30Context = (): G30Context => ({ units: props.linearUnit, kinsType: kinsType.value, epoch: connEpoch.value });
// Replies are bound to what they were SENT under (Codex R25/R26 OP-I03): a
// reply changes the stored line only when no newer reply is shown and in its
// connection and units, a captured position the draft only while nothing was
// entered since. Every ENTRY has its number (`draftRev`, a Discard too): a
// save's confirmation takes exactly the entries it sent.
let draftRev = 0, reqSeq = 0, appliedSeq = 0;
// A Discard while a capture is out drops that capture without a word (the
// operator asked for the stored values) — MT-I22.
let discardSeq = 0;
// What a save sent and no answer settled (axis → entry number): it may be
// stored. The next stored values settle it, another connection ends it unsure.
let g30Open: Record<string, number> | null = null;
/** …and its values: read back, they are this section's own change. */
let g30SentValues: G30Values | null = null;
let g30Moves: G30Moves = { axes: {}, captures: 0 };
/** What a number entry begins on (g30Form.ts G30Shown): the keypad takes it
 *  when it opens and hands the entry over on it (Codex R786 MT-I269). */
const g30Shown = (): G30Shown => ({ ctx: g30Context(), moves: g30Moves, captured: g30Draft.value?.captured ?? false });
onBeforeUnmount(registerShown("g30", g30Shown));
/** The stored values a save may be based on: every axis known, of this
 *  connection and unit. */
const g30Known = computed(() => g30StoredState.value !== "unknown"
  && g30Letters.value.every(l => g30Stored.value[l] != null) ? g30Stored.value : null);
/** An operator entry into a G30 field (the v-model.number cast, and an edit). */
function editDraft(letter: string, v: string | number | null | undefined) {
  const value = v == null || v === "" ? null : Number(v), now = g30Shown();
  if (entryFell(localShown<G30Shown>("g30") ?? now, now, letter)) {
    g30Ended.value = alsoEnded(g30Ended.value, letter, value);
    return;
  }
  g30Draft.value = enterAxis(g30Draft.value, letter, value, g30Stored.value, g30Context(), ++draftRev);
  g30Ended.value = null;
}
const ticket = (): G30Ticket => ({ seq: ++reqSeq, rev: draftRev, ctx: g30Context() });
const applies = (t: G30Ticket) => replyApplies(t, { appliedSeq, rev: draftRev, ctx: g30Context() });
/** The draft differs from what the section shows as stored (empty = empty). */
const g30Differs = (l: string) => axisDiffers(g30Draft.value, g30Stored.value, l);
const g30Dirty = computed(() => g30Letters.value.some(g30Differs));
const g30SaveCheck = computed(() => savePayload(g30Draft.value, g30Known.value, g30Letters.value));
const g30StoredLine = computed(() => {
  const state = g30StoredState.value === "confirmed" ? "confirmed by LinuxCNC"
    : g30StoredState.value === "file" ? `as of LinuxCNC's last synch${g30StoredAt.value ? ` (${fmtClock(g30StoredAt.value)})` : ""}`
    : g30StoredState.value === "unconfirmed" ? "not confirmed — refresh" : "unknown — refresh";
  return `Stored: ${state}${g30Dirty.value ? " · draft not saved" : ""}`;
});

/** The captured position is gone — ended, discarded, replaced by a new one: an
 *  entry begun in it falls with it. Not after its own save. */
function captureGone() {
  if (g30Draft.value?.captured) g30Moves = { ...g30Moves, captures: g30Moves.captures + 1 };
}
/** The draft against the new stored state or context; what ended is named. */
function keepDraft(r: { draft: G30Draft | null; ended: G30Ended | null }) {
  if (!r.draft) captureGone();
  if (r.draft !== g30Draft.value) g30Draft.value = r.draft;
  if (r.ended) g30Ended.value = r.ended;
}
function takeStored(t: G30Ticket, values: G30Values | undefined, state: "file" | "confirmed") {
  appliedSeq = t.seq;
  g30Open = null;
  g30Moves = movedBy(g30Moves, g30Draft.value, g30Stored.value, values ?? {}, g30SentValues);
  g30SentValues = null;
  g30Stored.value = { ...(values ?? {}) };
  g30StoredState.value = state;
  // The 3D view's tool-change pin follows a confirmed value at once (Codex R50 VP-I18).
  if (state === "confirmed") noteG30Confirmed(values);
  keepDraft(followStored(g30Draft.value, g30Stored.value));
}

async function loadG30() {
  const t = ticket();
  try {
    const data = await fetchG30();
    const may = applies(t);
    if (data.ok) {
      if (!may.stored) return;   // a newer reply is shown already
      takeStored(t, data.values, "file");
      g30StoredAt.value = data.mtime_ms ?? null;
    } else {
      g30Note.value = { kind: "error", text: `G30 read failed: ${data.error ?? "no data"}` };
    }
  } catch (e: any) {
    g30Note.value = { kind: "error", text: `G30 read failed: ${e?.message ?? String(e)}` };
  }
}

/** Run one G30 command; a lost reply is "not confirmed", never success. */
async function g30Request(msg: { cmd: "read_g30" } | { cmd: "capture_g30" } | { cmd: "set_g30"; values: Record<string, number>; based_on: Record<string, number> }) {
  g30Op.value = msg.cmd === "set_g30" ? "save" : msg.cmd === "capture_g30" ? "capture" : "read";
  try {
    return await request(msg, 15000);
  } finally {
    g30Op.value = null;
  }
}

/** Discard the G30 draft (P4-6, machine day F17, Codex MT433-03): back to
 *  the stored values, nothing written. A capture still out is dropped (its
 *  draft revision is gone); a SENT save is waited for — Discard does not
 *  abort a write, and its outcome stays shown. */
const g30DiscardWhy = computed(() => g30Op.value === "save" ? "Saving — wait for the answer" : undefined);
/** Something to discard: a draft that differs, or a capture still out —
 *  also from an unchanged draft (Codex R437 MT-I22) — and no sent save. */
const g30DiscardOpen = computed(() => (g30Dirty.value || g30Op.value === "capture") && g30Op.value !== "save");
function discardG30() {
  if (!g30DiscardOpen.value) return;
  captureGone();
  g30Draft.value = null;
  g30Ended.value = null;
  draftRev++;
  discardSeq++;
  g30Note.value = null;
}

async function refreshG30() {
  const t = ticket();
  const r = await g30Request({ cmd: "read_g30" });
  const may = applies(t);
  if (r?.ok) {
    if (!may.stored) return;
    takeStored(t, r.values, "confirmed");
    // An entry stays a draft while its own axis' stored value is unchanged —
    // typed BEFORE the press or during the read (P4-6, machine day F17)
    g30Note.value = g30Dirty.value ? { kind: "warn", text: "Stored G30 refreshed — your entry stays a draft" } : null;
  } else {
    if (r?.confirmed === false && may.stored) g30StoredState.value = "unconfirmed";
    g30Note.value = { kind: "error", text: r?.error ?? "No reply — G30 not confirmed" };
  }
}

async function captureG30() {
  const t = ticket();
  const d0 = discardSeq;
  const r = await g30Request({ cmd: "capture_g30" });
  if (!r?.ok || !r.current) {
    g30Note.value = { kind: "error", text: r?.error ?? "No reply — nothing taken over" };
    return;
  }
  // The position belongs to the request's frame, units and connection, and
  // to the draft as it was: another one takes nothing over.
  if (discardSeq !== d0) return;   // discarded while it was out: nothing taken, nothing to say
  if (!applies(t).draft) {
    g30Note.value = { kind: "warn", text: contextChanged(t.ctx, g30Context())
      ? "Capture dropped — units or kinematics changed" : "Capture dropped — the draft was edited meanwhile" };
    return;
  }
  // The origin is what the section SHOWS: a stored value that moved meanwhile
  // is said, never swapped in silently (Codex R22 OP22-02).
  captureGone();
  g30Draft.value = captureDraft(r.current, g30StoredState.value === "unknown" ? null : g30Stored.value, g30Letters.value, t.ctx, ++draftRev);
  g30Ended.value = null;
  const moved = g30Known.value && g30Letters.value.some(l => !sameG30(r.values?.[l], g30Stored.value[l]));
  g30Note.value = moved ? { kind: "warn", text: "Stored G30 changed meanwhile — refresh before saving" } : null;
}

async function saveG30() {
  const p = g30SaveCheck.value;
  if ("error" in p) return;
  const t = ticket();
  const sent = Object.fromEntries(Object.keys(p.values).map(l => [l, g30Draft.value!.axes[l]!.rev]));
  g30Open = sent;
  g30SentValues = p.values;
  const r = await g30Request({ cmd: "set_g30", ...p });
  const may = applies(t);
  if (r && r.confirmed !== false) {   // answered: written and confirmed, or refused
    g30Open = null;
    if (!r.ok) g30SentValues = null;
  }
  if (r?.ok) {
    if (g30Ended.value?.unsure) g30Ended.value = null;   // it ended while this answer was out
    // A newer entry typed while the save was out stays a draft — the
    // confirmation never replaces it (Codex R25 OP-I03).
    if (may.stored) {
      g30Draft.value = afterSave(g30Draft.value, sent, r.values ?? {});
      takeStored(t, r.values, "confirmed");
    }
    if (g30Dirty.value) {
      g30Note.value = { kind: "warn", text: "G30 saved — your newer entry is still a draft" };
      return;
    }
    g30Note.value = { kind: "ok", text: r.open_axes?.length
      ? `G30 saved — ${r.open_axes.join(", ")} has no limit in the INI` : "G30 saved — confirmed by LinuxCNC" };
    return;
  }
  if (!may.stored) { /* a newer reply is shown: this one only speaks */ }
  else if (r?.confirmed === true && r.values) {
    // The values LinuxCNC holds: an axis another one changed meanwhile ends
    // with its entry named, never re-based silently (Codex R22, R780).
    takeStored(t, r.values, "confirmed");
  } else if (r?.confirmed === false || r === null) {
    g30StoredState.value = "unconfirmed";
  }
  g30Note.value = { kind: "error", text: r?.error ?? "No reply — G30 not confirmed" };
}

// The draft belongs to its connection and units, a captured one to the
// kinematics mode too (Codex R22 OP22-02, R780 MT780-05): another one ends
// it, its values named. The stored values themselves become "unknown" with a
// reconnect or another unit — Save waits — and are read again; a late answer
// from before cannot bring them back (replyApplies).
watch(() => [props.linearUnit, connEpoch.value], () => {
  g30StoredState.value = "unknown";
  void loadG30();
});
watch(() => [props.linearUnit, kinsType.value, connEpoch.value], () => {
  keepDraft(followContext(g30Draft.value, g30Context(), g30Open));
}, { flush: "sync" });

/** What Settings asks before it closes (SettingsPanel): a draft or a capture
 *  under way — and a save on its way, which nothing closes over. */
defineExpose({
  g30Unsaved: g30DiscardOpen,
  g30Saving: computed(() => g30Op.value === "save"),
  discardG30,
});

onMounted(() => {
  loadTsParams();
  loadG30();
});

// The form follows the saved section — this tab's saves (a Reset) and the
// server's — and reads again whenever an entry was decided: one that fell
// leaves the section as it was, but this form showing the value typed (MT-I267).
watch(settingsVersion, loadTsParams);
</script>

<template>
  <div class="formGrid tsPanel">
    <!-- Only the G30 section stands without the server's settings: what became
         of its draft stays readable through a reconnect (Codex R780) -->
    <div v-if="!serverSettingsReady" class="emptyState loading wide">Waiting for server settings…</div>
    <template v-if="serverSettingsReady">
    <div v-if="setupNote" class="statusNote warn wide" role="alert"><span>{{ setupNote }}</span></div>
    <div v-if="machineState.kind !== 'not_set_up'" class="statusNote wide tsMachine"
         :class="machineState.kind === 'confirmed' ? 'ok' : 'warn'"><span class="textWithHelp"><span role="status">{{ machineText }}</span><HelpIcon
           label="LinuxCNC parameters">{{ TOOLSETTER_PARAMS_HELP }}</HelpIcon></span></div>
    <div v-if="pushError" class="statusNote error wide" role="alert"><span>{{ pushError }}</span></div>
    <!-- Toolsetter Position -->
    <div class="sub">Toolsetter Position (G53)</div>
    <FormField v-for="f in TS_POSITION_FIELDS" :key="f.key" :label="f.label" :unit="unitText(f.unit, linearUnit)" :state="tsStates[f.key]">
      <template #default="{ input }">
        <MachineInput v-bind="input" gate="toolsetterParam" type="number" v-model.number="tsParams[f.key]"
                      :min="f.min" :max="f.max" :integer="f.integer" @change="saveTsParams(f.key)" />
      </template>
      <template #help>{{ f.help }}</template>
    </FormField>

    <div class="sep"></div>
    </template>

    <!-- Tool change position (G30): a draft, saved as one confirmed write -->
    <div class="sub textWithHelp">Tool Change Position (G30)<HelpIcon label="Tool Change Position (G30)">The machine position a tool change and G30 move to. Save writes it into LinuxCNC, within each axis' limits.</HelpIcon></div>
    <FormField v-for="a in g30Axes" :key="a.letter" :label="`G30 ${a.letter}`" :unit="a.kind === 'rotary' ? '°' : linearUnit"
               :state="g30Differs(a.letter) ? 'draft' : null">
      <template #default="{ input }">
        <MachineInput v-bind="input" gate="toolsetterParam" type="number" :modelValue="shownG30(g30Draft, g30Stored, a.letter)"
                      @update:modelValue="v => editDraft(a.letter, v)" />
      </template>
    </FormField>
    <div class="text-muted wide g30Stored">{{ g30StoredLine }}</div>
    <div class="row-tight wide">
      <!-- No motion: Use Current Position fills the draft, Save writes it. -->
      <MachineBtn type="g30Capture" :disabled="g30Busy" @click="captureG30">Use Current Position</MachineBtn>
      <MachineBtn type="g30Save" :disabled="g30Busy || 'error' in g30SaveCheck"
                  :reason="'error' in g30SaveCheck ? g30SaveCheck.error : undefined" @click="saveG30">Save G30</MachineBtn>
      <MachineBtn type="g30Read" :disabled="g30Busy" @click="refreshG30">Refresh</MachineBtn>
      <MachineBtn type="g30Discard" :disabled="!g30DiscardOpen" :reason="g30DiscardWhy"
                  aria-label="Discard G30 draft" @click="discardG30">Discard</MachineBtn>
    </div>
    <div v-if="g30Ended" class="statusNote warn wide" role="alert" data-g30="ended"><span>{{ endedText(g30Ended, v => fmtNum(v, linearUnit === 'in' ? 4 : 3)) }}</span></div>
    <div v-if="g30Note" class="statusNote wide" data-g30="note" :class="g30Note.kind" :role="g30Note.kind === 'ok' ? undefined : 'alert'"><span>{{ g30Note.text }}</span></div>

    <template v-if="serverSettingsReady">
    <div class="sep"></div>

    <!-- Probe Settings -->
    <div class="sub">Probe Settings</div>
    <FormField v-for="f in TS_PROBE_FIELDS" :key="f.key" :label="f.label" :unit="unitText(f.unit, linearUnit)" :state="tsStates[f.key]">
      <template #default="{ input }">
        <MachineInput v-bind="input" gate="toolsetterParam" type="number" v-model.number="tsParams[f.key]"
                      :min="f.min" :max="f.max" :integer="f.integer" @change="saveTsParams(f.key)" />
      </template>
      <template #help>{{ f.help }}</template>
    </FormField>

    <div class="sep"></div>

    <!-- Options -->
    <div class="sub">Options</div>
    <FormField v-for="f in TS_OPTION_FIELDS" :key="f.key" :label="f.label" :unit="unitText(f.unit, linearUnit)" :state="tsStates[f.key]">
      <template #default="{ input }">
        <MachineInput v-bind="input" gate="toolsetterParam" type="number" v-model.number="tsParams[f.key]"
                      :min="f.min" :max="f.max" :integer="f.integer" @change="saveTsParams(f.key)" />
      </template>
      <template #help>{{ f.help }}</template>
    </FormField>
    <div class="toggleGrid wide">
      <MachineToggle gate="toolsetterParam" v-model="tsUseToolTable" label="Use Tool Table" help="Starts the search just above the expected tip — faster. Off for new or unmeasured tools." />
      <MachineToggle gate="toolsetterParam" v-model="tsGoBackToStart" label="Return to Start" help="After measuring: back to the X/Y where M600 was called, at the top. Z stays up; the program descends." />
      <MachineToggle gate="toolsetterParam" v-model="tsDisablePrePos" label="Skip G30 Pre-Position" help="Go straight to the setter without the G30 move — only if nothing is in the way." />
      <MachineToggle gate="toolsetterParam" v-model="tsLastTry" label="Last Try Without Table" help="The last retry ignores the tool table and starts from spindle zero height." />
    </div>
    <FormField label="Brake After" group wide>
      <template #default="{ group }">
        <div v-bind="group" class="radioGroup inline">
          <label v-for="v in [0, 1, 2]" :key="v"><MachineRadio gate="toolsetterParam" name="brakeAfter" :value="v" v-model.number="tsParams.brakeAfter" @update:modelValue="saveTsParams('brakeAfter')" /> {{ BRAKE_LABELS[v] }}</label>
        </div>
      </template>
      <template #help>Stop after measuring: None, M00 (always) or M01 (with optional stop on).</template>
    </FormField>
    <FormField label="Spindle Stop" group wide>
      <template #default="{ group }">
        <div v-bind="group" class="radioGroup inline">
          <label v-for="v in [5, 500]" :key="v"><MachineRadio gate="toolsetterParam" name="spindleStopM" :value="v" v-model.number="tsParams.spindleStopM" @update:modelValue="saveTsParams('spindleStopM')" /> {{ `M${v}` }}</label>
        </div>
      </template>
      <template #help>M5 stops the spindle; M500 also waits until it has stopped (VFD).</template>
    </FormField>

    <div class="sep"></div>

    <!-- Diameter Offset -->
    <div class="sub">Diameter Offset</div>
    <FormField v-for="f in TS_OFFSET_FIELDS" :key="f.key" :label="f.label" :unit="unitText(f.unit, linearUnit)" :state="tsStates[f.key]">
      <template #default="{ input }">
        <MachineInput v-bind="input" gate="toolsetterParam" type="number" v-model.number="tsParams[f.key]"
                      :min="f.min" :max="f.max" :integer="f.integer" @change="saveTsParams(f.key)" />
      </template>
      <template #help>{{ f.help }}</template>
    </FormField>
    <FormField label="Offset Direction" group wide>
      <template #default="{ group }">
        <div v-bind="group" class="radioGroup inline">
          <label v-for="v in [0, 1, 2, 3]" :key="v"><MachineRadio gate="toolsetterParam" name="offsetDirection" :value="v" v-model.number="tsParams.offsetDirection" @update:modelValue="saveTsParams('offsetDirection')" /> {{ OFFSET_DIR_LABELS[v] }}</label>
        </div>
      </template>
      <template #help>Side of the off-centre touch — pick the one away from clamps.</template>
    </FormField>

    <div class="sep"></div>

    <!-- Edge-Finder -->
    <div class="sub">Edge-Finder</div>
    <FormField v-for="f in TS_FINDER_FIELDS" :key="f.key" :label="f.label" :unit="unitText(f.unit, linearUnit)" :state="tsStates[f.key]">
      <template #default="{ input }">
        <MachineInput v-bind="input" gate="toolsetterParam" type="number" v-model.number="tsParams[f.key]"
                      :min="f.min" :max="f.max" :integer="f.integer" @change="saveTsParams(f.key)" />
      </template>
      <template #help>{{ f.help }}</template>
    </FormField>
    <FormField label="Probe Tool #">
      <template #default="{ field }">
        <output v-bind="field" class="formValue">T{{ probeTool }}</output>
      </template>
      <template #help>Tool number of the probe (Settings › Probing) — load it before probing.</template>
    </FormField>

    <!-- A reset sits at the end of its section, right (design wave D4, N65) -->
    <div class="resetRow wide">
      <MachineBtn type="resetProtected" @click="emit('resetSection', 'toolsetter')">Reset Toolsetter</MachineBtn>
    </div>
    </template>
  </div>
</template>

<style scoped>
.tsPanel > .sep { margin: var(--gap-controls) 0; }
.toggleGrid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--gap-controls);
}
</style>
