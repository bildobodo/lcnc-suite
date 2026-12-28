<script setup lang="ts">
// Probing › Surface as five steps with a picture each (operator 2026-12-20 /
// 2026-12-26): probe, zero, grid, scan, cut. The marks come from the machine
// (surfaceGuide.ts), never from a press; every step can be opened at any
// time, and none starts the next by itself. The scan's values, the jobs and
// the compensation stay the panel's own — this only shows and asks.
import { computed, nextTick, onUnmounted, ref, shallowRef, useTemplateRef, watch } from "vue";
import { ChevronRight } from "lucide-vue-next";
import MachineBtn from "./MachineBtn.vue";
import MachineInput from "./MachineInput.vue";
import FormField from "./FormField.vue";
import TabNav from "./TabNav.vue";
import GuideGlyph from "./GuideGlyph.vue";
import JobGlyph from "./JobGlyph.vue";
import GuideScene from "./GuideScene.vue";
import GridPicture from "./GridPicture.vue";
import { tabIds } from "./tabIds";
import { fmtNum, NO_VALUE } from "./format";
import { g5xLabel } from "./wcs";
import { INPUT_DEFS } from "./machineControls";
import { usePermissions } from "./permissions";
import { featureShown } from "./features";
import { scanRun, status, viewerGcode } from "./lcncWs";
import { fetchScanPoints } from "./lcncApi";
import { sameGrid, timeLeft, type ScanPoints } from "./scanRun";
import { SCAN_FIELDS, unitText } from "./probeFields";
import { confirmedToolsetter, loadHoldKey, useLoadRefusal, useLoadTool, useToolsetterJob } from "./toolsetterVars";
import { timeOfDay } from "./probeMachine";
import type { ProbeDefaults } from "./defaults";
import type { FieldState } from "./fieldState";
import type { SurfaceMap } from "./surfaceMap";
import { BESIDE_MAP, UNKNOWN_MAP, measuredZ } from "./surfaceMapView";
import type { WcsTableRow } from "./viewer/wcsEpochs";
import { GUIDE_LABELS, GUIDE_STEPS, covers, cutterIn, depthNote, g92Refusal, guideStart, guideStates, type GuideFacts, type GuideStep } from "./surfaceGuide";
import { keptZero, scanZero, zeroNow as keyNow } from "./surfaceKept";
import { toolOffsetWarning } from "./viewer/toolOffsetState";
import { dragStep, fitRect, missedPlaces, gridRefusal, type GridJob, type GridRect } from "./surfaceGrid";
import { coverageOf, liveZero, programCuts, toWork, type ProgramAnswer } from "./surfaceProgram";
import { programState } from "./surfaceCoverage";
import { wcsTerms } from "./viewer/partFrame";

const props = defineProps<{
  probing: boolean;
  linearUnit: string;
  /** the map the gateway may switch on now */
  map: SurfaceMap | null;
  /** the pin; null = not read (never OFF) */
  on: boolean | null;
  eoffsetZ: number | null;
  surfacePoints: [number, number, number][] | null;
  surfaceState?: { points: string; pointsError: string | null; grid: string; gridError: string | null };
  states: Record<string, FieldState>;
  sectionLine: { text: string; refused: boolean };
  /** the probe's number as the server holds it: what a job sends (#3014) */
  probeTool: number;
  /** the probe routines are switched on */
  canProbe: boolean;
  /** the probe's input is up */
  probeInput: boolean;
  /** where the corner probe may stand: the settings the job runs with, never
   *  an entry the server did not take; null = not read */
  stepOff: number | null;
  maxZ: number | null;
}>();
/** The panel's own form (one object, one draft). */
const params = defineModel<Omit<ProbeDefaults, "autoZero">>("params", { required: true });
const emit = defineEmits<{
  (e: "save", fields: (keyof ProbeDefaults)[]): void;
  /** Outside's own cell: the front left corner, or Z alone */
  (e: "probe", cell: "fl" | "z"): void;
  (e: "scan"): void;
  (e: "compensation", enable: boolean): void;
  (e: "retryPoints"): void;
  (e: "retryGrid"): void;
  (e: "openTab", tab: "tools" | "program" | "mdi"): void;
}>();

const can = usePermissions();
const loadTool = useLoadTool(), loadRefusal = useLoadRefusal(), toolsetterJob = useToolsetterJob();
const inch = computed(() => props.linearUnit === "inch");

const grid = computed<GridJob>(() => ({ x0: params.value.scanX0, x1: params.value.scanX1, y0: params.value.scanY0, y1: params.value.scanY1,
                                        nx: params.value.scanXProbes, ny: params.value.scanYProbes }));
const st = computed(() => status.value?.data ?? {});
const tool = computed<number | null>(() => st.value.tool_number ?? null);
const g5x = computed<number[] | undefined>(() => st.value.g5x_offset), g92 = computed<number[] | undefined>(() => st.value.g92_offset);
const live = computed(() => liveZero(st.value));
const zeroAt = computed(() => { const t = live.value && wcsTerms(live.value); return t ? [t.ox, t.oy, t.oz] : [null, null, null]; });
/** Why the zero shown lays out nothing. */
const g92Why = computed(() => g92Refusal(g92.value));
const fixture = computed<number | null>(() => st.value.g5x_index ?? null);
// The program's answer, and what it is of.
const program = shallowRef<ProgramAnswer>({ why: "Program not read yet" });
const readFor = shallowRef<unknown[]>([]);
const asked = () => [viewerGcode.value, keyNow.value, props.map?.id, programState.value];
/** The answer is of what stands there now. */
const current = computed(() => asked().every((v, i) => v === readFor.value[i]));
const cuts = computed(() => "cuts" in program.value ? program.value.cuts : null);
const noFit = computed(() => g92Why.value ?? ("why" in program.value ? program.value.why : program.value.part));
/** A cutter without a length on a machine with a toolsetter: measuring it is
 *  the next thing. Without a toolsetter a length of 0 may be how it is run. */
const unmeasured = computed(() => featureShown.toolsetter.value && !st.value.tool_length && cutterIn({ tool: tool.value, probeTool: props.probeTool }));
const setter = computed(() => confirmedToolsetter());
// The scan that runs, or the last one over the grid the form holds now.
const run = computed(() => { const r = scanRun.value; return r && (r.state === "running" || r.state === "ended" || sameGrid(r.grid, grid.value)) ? r : null; });
const scanning = computed(() => run.value?.state === "running" || run.value?.state === "ended");
/** Of a program known only in part: that it runs out of the grid, never that it does not. */
const covered = computed(() => {
  if (!cuts.value || gridRefusal(grid.value) !== null || g92Why.value !== null || !current.value) return null;
  const all = covers(grid.value, cuts.value.rect);
  return all && "part" in program.value ? null : all;
});
const facts = computed<GuideFacts>(() => ({
  tool: tool.value, probeTool: props.probeTool, map: props.map, on: props.on,
  zeroKept: keyNow.value !== null && keyNow.value === keptZero.value,
  covered: covered.value,
  onMap: current.value && "onMap" in program.value ? program.value.onMap : null,
  unmeasured: unmeasured.value, gridWhy: gridRefusal(grid.value), scan: run.value?.state ?? null, missed: run.value?.missed ?? 0,
}));
const marks = computed(() => guideStates(facts.value));
const zeroName = computed(() => fixture.value === null ? NO_VALUE : g5xLabel(fixture.value));
const probeIn = computed(() => facts.value.tool === facts.value.probeTool);
const notProbe = computed(() => tool.value !== null && !probeIn.value ? `T${props.probeTool} is not in the spindle` : undefined);

// ── The program under the grid ──
// Read when the program or a zero changes, never per status — in whichever
// step: that the program runs past the map is said on the step row.
// The fixture with it: another one with the same numbers is another zero.
const programKey = computed(() => JSON.stringify([fixture.value, g5x.value, g92.value, st.value.rotation_xy, st.value.wcs_table]));
watch([viewerGcode, programKey, () => props.map?.id, programState], () => {
  program.value = programCuts(viewerGcode.value, live.value, st.value.wcs_table as WcsTableRow[] | undefined, props.map?.corners ?? null, programState.value);
  readFor.value = asked();
}, { immediate: true });
/** The map's area as the grid's fields count. */
const scannedAt = computed(() => props.map && live.value ? toWork(live.value, props.map.corners) : null);

// ── The step ──
const TABS = GUIDE_STEPS.map((id, i) => ({ id, label: `${i + 1} ${GUIDE_LABELS[id]}` }));
const step = ref<GuideStep>(guideStart(facts.value));
// Opened before the first status: once it is read, where the work stands.
if (!status.value) {
  const stop = watch(status, () => { step.value = guideStart(facts.value); stop(); });
}
// A press on a step's own button takes that button away: the focus goes to the
// step row, never to the page (there Space is Cycle Start).
const root = useTemplateRef<HTMLElement>("root");
watch([step, probeIn, () => props.on, () => props.map === null], () => {
  if (!root.value?.contains(document.activeElement)) return;
  void nextTick(() => {
    if (document.activeElement === document.body) root.value?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')?.focus();
  });
}, { flush: "pre" });

// ── The scan's points ──
const points = shallowRef<ScanPoints | null>(null);
const pointsWhy = ref<string | null>(null);
let asking: AbortController | null = null, again: ReturnType<typeof setTimeout> | undefined;
async function readPoints() {
  clearTimeout(again);
  asking?.abort();
  const r = run.value;
  if (points.value && points.value.n !== r?.n) points.value = null;
  if (!r || !r.v) { pointsWhy.value = null; return; }
  const mine = asking = new AbortController();
  try {
    const got = await fetchScanPoints(r.n, r.v, mine.signal);
    if (asking === mine) { points.value = got; pointsWhy.value = null; }
  } catch (e) {
    if (asking !== mine || mine.signal.aborted) return;
    pointsWhy.value = e instanceof Error ? e.message : String(e);
    again = setTimeout(() => { void readPoints(); }, 2000);
  }
}
watch(() => run.value && `${run.value.n} ${run.value.v}`, () => { void readPoints(); }, { immediate: true });
watch([run, keyNow], () => {
  const r = run.value;
  if (r?.state === "running" && scanZero.value?.n !== r.n) scanZero.value = { n: r.n, key: keyNow.value };
}, { immediate: true });
/** Where the last scan touched nothing, in the zero it ran in: the Grid step
 *  shows it while the grid is changed — until another scan, or another zero.
 *  Not after a reload, nor for a scan this page did not see run. */
const missedRun = shallowRef<{ n: string; at: [number, number][] } | null>(null);
watch([points, run], () => {
  const r = run.value, p = points.value;
  if (r?.state !== "stopped" || p?.n !== r.n || !p.missed.length) return;
  missedRun.value = { n: r.n, at: missedPlaces(r.grid, p.missed) };
});
const missedAt = computed(() => {
  const m = missedRun.value, z = scanZero.value;
  return m && m.n === scanRun.value?.n && z?.n === m.n && z.key !== null && z.key === keyNow.value ? m.at : [];
});
onUnmounted(() => { clearTimeout(again); asking?.abort(); asking = null; });
/** The heights are chosen for another scan: their picture, not the last one's points. */
const heightsFor = ref<string | null>(null);
const shownRun = computed(() => run.value && (scanning.value || heightsFor.value !== run.value.n) ? run.value : null);
const left = computed(() => run.value?.state === "ended" ? "Reading the scan" : timeLeft(run.value?.leftS ?? null));
const stopped = computed(() => run.value?.state !== "stopped" ? null
  : run.value.missed ? `${run.value.missed} ${run.value.missed === 1 ? "point" : "points"} touched nothing — beside the part, or lower than the depth`
  : run.value.why ?? "Scan stopped — no map made");
function saveField(key: keyof ProbeDefaults) {
  if (step.value === "scan") heightsFor.value = scanRun.value?.n ?? null;
  emit("save", [key]);
}

function takeRect(r: GridRect) {
  Object.assign(params.value, { scanX0: r.x0, scanX1: r.x1, scanY0: r.y0, scanY1: r.y1 });
  emit("save", ["scanX0", "scanX1", "scanY0", "scanY1"]);
}
const GRID_FIELDS = SCAN_FIELDS.slice(0, 6), HEIGHT_FIELDS = SCAN_FIELDS.slice(6);
const fields = computed(() => step.value === "grid" ? GRID_FIELDS : step.value === "scan" ? HEIGHT_FIELDS : []);
const shortDepth = computed(() => depthNote(params.value.scanSafeZ, params.value.scanDepthZ));
const heights = computed(() => props.map && `Z ${measuredZ(props.map, inch.value)}`);
/** The map does not hold the program: only another scan helps. */
const rescan = computed(() => facts.value.onMap === false && !scanning.value);
const unsure = computed(() => props.map && current.value && !scanning.value && ["unknown", "waits"].includes(coverageOf(program.value)));
const lengthWarn = computed(() => st.value.tool_number ? toolOffsetWarning(st.value) : null);
/** A tool that cuts, and whose length is known: only then is ON the next thing. */
const cutReady = computed(() => cutterIn(facts.value) && !!st.value.tool_length);
const toolLength = computed(() => st.value.tool_length ? `L ${fmtNum(st.value.tool_length, 3)}` : "No length");
/** The tool table's Measure Current. */
function measure() {
  if (tool.value) void toolsetterJob("Measure Tool", tool.value);
}
function keepZero() {
  keptZero.value = keyNow.value;
  step.value = "grid";
}
const count = computed(() => facts.value.gridWhy === null ? `${grid.value.nx * grid.value.ny} points` : NO_VALUE);
const mapLine = computed(() => props.map ? `Map of ${timeOfDay(props.map.at * 1000)} · ${props.map.points} points` : "No map yet");
</script>

<template>
  <div ref="root" class="stack-controls surfaceGuide">
    <TabNav v-model="step" :tabs="TABS" label="Surface map steps" id-base="guide" :columns="5">
      <template #default="{ tab }">
        <span class="stepFace">
          <GuideGlyph :step="tab.id" />
          <span>{{ tab.label }}</span>
          <span v-if="marks[tab.id] === 'done'" class="stepMark text-ok" role="img" aria-label="done">✓</span>
          <span v-else-if="marks[tab.id] === 'bad'" class="stepMark text-warn" role="img" aria-label="needs attention">!</span>
        </span>
      </template>
    </TabNav>

    <div class="stack-controls" role="tabpanel" :id="tabIds('guide', step).panel" :aria-labelledby="tabIds('guide', step).tab" :data-guide="step">
      <div class="picture">
        <GridPicture v-if="step === 'grid'" :grid="grid" :cuts="cuts" :missedAt="missedAt" :scanned="scannedAt" :zero="zeroName" :inch="inch" :editable="can[INPUT_DEFS.scanParam.gate]" @change="takeRect" />
        <GridPicture v-else-if="step === 'scan' && shownRun" :grid="shownRun.grid" :cuts="cuts" :zero="zeroName" :inch="inch" :editable="false"
                     :scan="{ points, runs: shownRun.state === 'running' }" />
        <GuideScene v-else :scene="step === 'scan' ? 'heights' : step" :tool="tool" :probeTool="probeTool" :on="on"
                    :safeZ="params.scanSafeZ" :depth="params.scanDepthZ" :touched="probeInput" :stepOff="stepOff" :maxZ="maxZ" :unit="linearUnit" />
      </div>

      <div v-if="g92Why && (step === 'zero' || step === 'grid' || step === 'scan')" class="statusNote warn" role="status">
        <span>{{ g92Why }}</span>
        <MachineBtn type="guideNext" @click="emit('openTab', 'mdi')">Open MDI</MachineBtn>
      </div>

      <template v-if="step === 'probe'">
        <div class="acts">
          <MachineBtn v-if="!probeIn" type="toolLoad" variant="primary" :hold-key="loadHoldKey(probeTool)" :disabled="probing || !!loadRefusal" :reason="loadRefusal" @click="loadTool(probeTool)">Load T{{ probeTool }}</MachineBtn>
          <MachineBtn v-else type="guideNext" variant="primary" @click="step = 'zero'">Next<ChevronRight :size="16" aria-hidden="true" /></MachineBtn>
          <MachineBtn v-if="map" type="guideNext" :title="mapLine" @click="step = 'cut'">Use the Map</MachineBtn>
        </div>
      </template>

      <template v-else-if="step === 'zero'">
        <div class="between">
          <b>{{ zeroName }} zero now</b>
          <span class="text-muted mono">X {{ fmtNum(zeroAt[0], 3) }}&ensp;Y {{ fmtNum(zeroAt[1], 3) }}&ensp;Z {{ fmtNum(zeroAt[2], 3) }}</span>
        </div>
        <div class="acts">
          <template v-if="canProbe">
            <MachineBtn type="guideProbe" data-probe-op="probe_front_left_top_corner" :disabled="!!notProbe" :reason="notProbe"
                        title="Probe the corner and set X, Y and Z" @click="emit('probe', 'fl')"><JobGlyph job="corner" />Probe XYZ Zero</MachineBtn>
            <MachineBtn type="guideProbe" data-probe-op="probe_z_minus_wco" :disabled="!!notProbe" :reason="notProbe"
                        title="Probe the top and set Z only" @click="emit('probe', 'z')"><JobGlyph job="z" />Probe Z Zero</MachineBtn>
          </template>
          <MachineBtn type="guideNext" :disabled="keyNow === null || !!g92Why" :reason="g92Why ?? 'Zero not read — try again'" @click="keepZero">Keep Zero</MachineBtn>
        </div>
      </template>

      <div v-if="fields.length" class="formGrid" :class="{ six: step === 'grid' }">
        <FormField v-for="f in fields" :key="f.key" :label="f.label" :unit="unitText(f.unit, linearUnit)" :state="states[f.key]">
          <template #default="{ input }">
            <MachineInput v-bind="input" gate="scanParam" type="number" v-model.number="params[f.key]"
                          :min="f.min" :max="f.max" :integer="f.integer" @change="saveField(f.key)" />
          </template>
          <!-- the grid's six: the picture over them says what each is -->
          <template v-if="step !== 'grid'" #help>{{ f.help }}</template>
        </FormField>
        <!-- A refused field is said in every step; what the job runs with, where the job starts (below) -->
        <div v-if="sectionLine.refused" class="sectionLine refused" :title="sectionLine.text" role="status"
             data-section-line="probe">{{ sectionLine.text }}</div>
      </div>

      <template v-if="step === 'grid'">
        <div v-if="facts.gridWhy" class="statusNote warn" role="status">{{ facts.gridWhy }}</div>
        <div class="acts">
          <MachineBtn type="guideFit" :variant="facts.covered === false ? 'primary' : undefined" :disabled="!!noFit" :reason="noFit" @click="cuts && takeRect(fitRect(cuts.rect, dragStep(inch)))">Fit to Program</MachineBtn>
          <MachineBtn type="guideNext" :variant="facts.covered === false || (stopped && run?.missed) ? undefined : 'primary'" :disabled="!!facts.gridWhy" :reason="facts.gridWhy ?? undefined" @click="step = 'scan'">Next<ChevronRight :size="16" aria-hidden="true" /></MachineBtn>
        </div>
      </template>

      <template v-if="step === 'scan' || step === 'cut'">
        <div v-if="surfaceState?.points === 'error'" class="statusNote error" role="alert">
          <span>Surface points: {{ surfaceState.pointsError }}</span>
          <MachineBtn type="retry" @click="emit('retryPoints')">Retry</MachineBtn>
        </div>
        <div v-if="surfaceState?.grid === 'error'" class="statusNote error" role="alert">
          <span>Grid: {{ surfaceState.gridError }}</span>
          <MachineBtn type="retry" @click="emit('retryGrid')">Retry</MachineBtn>
        </div>
        <div v-if="!map && surfacePoints?.length" class="statusNote warn">No complete map — scan first</div>
        <div v-if="rescan || unsure" class="statusNote warn" role="status">{{ rescan ? BESIDE_MAP : UNKNOWN_MAP }}</div>
      </template>

      <template v-if="step === 'scan'">
        <div v-if="shortDepth" class="statusNote warn" role="status">{{ shortDepth }}</div>
        <div v-if="pointsWhy" class="statusNote error" role="alert">Scan points not read: {{ pointsWhy }}</div>
        <div v-if="stopped" class="statusNote warn" role="status">{{ stopped }}</div>
        <div v-if="run && scanning" class="between">
          <b>{{ run.done + run.missed }} of {{ run.grid.nx * run.grid.ny }}</b>
          <span v-if="run.missed" class="text-warn">{{ run.missed }} touched nothing</span>
          <span v-if="left" class="text-muted">{{ left }}</span>
        </div>
        <!-- One line for both: the picture has the room of the second -->
        <div v-else class="between">
          <b v-if="map || !stopped">{{ count }}</b>
          <span v-if="!sectionLine.refused" class="sectionLine" role="status" data-section-line="probe">{{ sectionLine.text }}</span>
          <span v-if="map || !stopped" class="text-muted">{{ map ? `Map of ${timeOfDay(map.at * 1000)}` : mapLine }}<template v-if="heights"> · {{ heights }}</template></span>
        </div>
        <div class="acts">
          <MachineBtn v-if="stopped && run?.missed" type="guideNext" variant="primary" @click="step = 'grid'">Change Grid</MachineBtn>
          <MachineBtn type="surfaceScan" :variant="(map && !rescan) || scanning || (stopped && run?.missed) ? undefined : 'primary'" data-probe-op="surface_scan" :disabled="!!(g92Why ?? facts.gridWhy ?? notProbe)"
                      :reason="g92Why ?? facts.gridWhy ?? notProbe" @click="emit('scan')">Start Scan</MachineBtn>
          <MachineBtn v-if="map && !scanning && !stopped" type="guideNext" :variant="rescan ? undefined : 'primary'" @click="step = 'cut'">Next<ChevronRight :size="16" aria-hidden="true" /></MachineBtn>
        </div>
      </template>

      <template v-else-if="step === 'cut'">
        <div class="between">
          <b>{{ tool === null ? NO_VALUE : tool === 0 ? "No tool" : `T${tool}` }}<template v-if="tool && probeIn"> · the probe</template></b>
          <span v-if="tool" class="mono" :class="{ 'text-warn': lengthWarn || !st.tool_length }" :title="lengthWarn?.text">{{ lengthWarn?.text ?? toolLength }}</span>
          <span v-if="on === true && eoffsetZ !== null" class="text-muted mono">Offset Z {{ fmtNum(eoffsetZ, 4) }}</span>
          <span class="text-muted">{{ mapLine }}<template v-if="heights"> · {{ heights }}</template></span>
        </div>
        <div v-if="on === true" class="acts">
          <MachineBtn type="compOff" @click="emit('compensation', false)">Disable</MachineBtn>
          <MachineBtn v-if="unmeasured" type="toolMeasure" :hold-key="`measure:T${tool ?? 0}`" :disabled="probing || !setter.ok" :reason="setter.ok ? undefined : setter.reason" @click="measure">Measure Tool</MachineBtn>
          <MachineBtn type="guideNext" :variant="unmeasured ? undefined : 'primary'" @click="emit('openTab', 'program')">Open Program</MachineBtn>
        </div>
        <div v-else class="acts">
          <MachineBtn v-if="unmeasured" type="toolMeasure" :hold-key="`measure:T${tool ?? 0}`" :disabled="probing || !setter.ok" :reason="setter.ok ? undefined : setter.reason" @click="measure">Measure Tool</MachineBtn>
          <MachineBtn v-else type="guideNext" :variant="cutReady ? undefined : 'primary'" @click="emit('openTab', 'tools')">Choose Tool</MachineBtn>
          <MachineBtn type="compOn" :variant="cutReady && !rescan ? 'primary' : 'default'" :disabled="!map || on === null"
                      :reason="on === null ? 'Compensation state not read' : 'No complete map — scan first'"
                      @click="emit('compensation', true)">Enable</MachineBtn>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.stepFace { position: relative; display: grid; justify-items: center; }
.stepMark { position: absolute; top: 0; right: calc(-1 * var(--gap-controls)); font-weight: var(--fw-bold); font-size: var(--fs-lg); }
/* As high as the pane allows (operator 2026-12-28): what the steps, the fields
   and the buttons of the fullest step leave of it (.probePanel.guided) — one
   height in every step, but the grid's, which has a line less under it and is
   the one that is worked in. Read from the pane, never from what is under the
   picture: a note that comes moves no field. */
.picture { height: clamp(169px, calc(100cqh - var(--guide-rest)), 58cqw); border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--bg); overflow: hidden; }
/* What to do next stands at the pane's edge however low the pane is. */
.acts { position: sticky; bottom: 0; z-index: var(--z-pane-overlay); margin-top: calc(-1 * var(--gap-tight)); padding-top: var(--gap-tight); background: var(--panel); display: grid; grid-auto-flow: column; grid-auto-columns: minmax(max-content, 1fr); gap: var(--gap-controls); }
[data-guide="grid"] .picture { height: clamp(169px, calc(100cqh - var(--guide-rest) + var(--guide-line)), 58cqw); }
.between { display: flex; flex-wrap: wrap; justify-content: space-between; column-gap: var(--gap-controls); }
</style>
