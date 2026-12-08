<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import {
  bindingGeneration, loadCameraDefaults, ownSaveEnds, saveCameraDefaults, serverSettingsReady, settingsVersion,
  takeNewerSection, type CameraDefaults, type TakenState,
} from "./defaults";
import { cameraStreamUrl, fetchCameraStatus } from "./lcncApi";
import {
  decideCamera, nextRetry, pageNonce, parseCameraStatus, POLL_MS, POLL_TIMEOUT_MS, RETRY_START_MS,
  type CameraStatus, type LocalState,
} from "./cameraView";
import MachineBtn from "./MachineBtn.vue";
import { X, Minus, Maximize2 } from "lucide-vue-next";

const props = defineProps<{ visible: boolean }>();
const emit = defineEmits<{ (e: "close"): void }>();

// ─── Settings ────────────────────────────────────────────────
const cd = loadCameraDefaults();
const showCrosshair = ref(cd.showCrosshair);
const showCircle = ref(cd.showCircle);
const showGrid = ref(cd.showGrid);
const circleRadius = ref(cd.circleRadius);
const gridSpacing = ref(cd.gridSpacing);
const overlayOpacity = ref(cd.overlayOpacity);
const overlayColor = ref(cd.overlayColor);

// The card's place and size as stored. A settings bump of ANY section re-ran
// this watcher and put the card back on the stored layout — during a drag or
// resize, and on the echo of its own earlier save (found 2026-12-06: the M6
// merge gate's camera.spec run). The stored layout is taken only when the
// server's camera section is NEWER than what the card holds — told by the
// section's REVISION, never by its values (R602 MT-I98: another tab of the
// same device may return to an earlier layout on purpose; a list of the
// card's own earlier values refused that newer state as an "echo"):
//  - never during a gesture;
//  - never while this tab's own camera save is on its way — what arrives
//    meanwhile is its echo or a state it overwrites (a stale refusal brings
//    the server's state: taken then, even at a revision the card took);
//  - only a revision above the one the card last took and above every one
//    its own saves got (an echo of an earlier own save lies below);
//  - a new binding (another device profile, a reconnect) inherits nothing.
// What it takes is the server's newest state as ONE pair of revision and
// content (`takeNewerSection`), never the cache under the highest number: a
// newer state that came while the card waited survives an older frame after
// it (R606 MT-I98). The card looks at every end of its wait — a settings
// change, every end of its own save, the end of a gesture — and once at setup.
const taken: TakenState = { rev: -1, gen: bindingGeneration(), stale: 0 };
let layoutGesture = false;          // a drag or a resize under way

function takeNewest(): void {
  const u = takeNewerSection<CameraDefaults>("camera", taken, layoutGesture);
  if (!u) return;
  pipW.value = u.pipWidth;
  pipH.value = u.pipHeight;
  if (u.pipX >= 0) pipX.value = u.pipX;
  if (u.pipY >= 0) pipY.value = u.pipY;
}

// Re-read when another client changes camera settings — and at every end of
// this tab's own save (a newer state may have come while it was on its way)
watch([settingsVersion, ownSaveEnds], () => {
  const u = loadCameraDefaults();
  showCrosshair.value = u.showCrosshair;
  showCircle.value = u.showCircle;
  showGrid.value = u.showGrid;
  circleRadius.value = u.circleRadius;
  gridSpacing.value = u.gridSpacing;
  overlayOpacity.value = u.overlayOpacity;
  overlayColor.value = u.overlayColor;
  takeNewest();
});

// ─── PIP position & size ─────────────────────────────────────
const MIN_W = 160;
const MIN_H = 120;

const pipW = ref(cd.pipWidth);
const pipH = ref(cd.pipHeight);
const pipX = ref(cd.pipX);  // -1 = auto (bottom-right)
const pipY = ref(cd.pipY);
const minimized = ref(false);
takeNewest();                       // the stored layout the card starts from is a taken one

const containerRef = ref<HTMLDivElement | null>(null);

function getContainerRect(): DOMRect | null {
  const el = containerRef.value?.parentElement;
  return el ? el.getBoundingClientRect() : null;
}

// The place the card is SHOWN: the saved one clamped into the viewer as it
// is laid out now (operator 2026-12-05: after a browser resize the camera
// window could sit off-screen in the 3D viewer — the drag clamps, a resize
// did not). The saved place stays: a larger window brings the card back to
// it. Sizes come from a ResizeObserver (after the layout, never a read in
// the task that changed the DOM); before the first report the saved place is
// shown as it is.
const boxW = ref(0);
const boxH = ref(0);
const cardW = ref(0);
/** The card's height without its content: the head and the borders (Codex
 *  R581 MT581-01 — a card taller than the viewer kept its bottom and the
 *  resize grip cut off). Measured from the head, never from the card, so it
 *  does not depend on the height it limits. */
const chromeH = ref(0);
const headRef = ref<HTMLDivElement | null>(null);
let sizeObserver: ResizeObserver | null = null;
const shownW = computed(() => (boxW.value > 0 ? Math.min(pipW.value, boxW.value) : pipW.value));
/** The content height shown: the saved one, at most what the viewer leaves
 *  under the head — the whole card, its grip included, stays reachable. */
const shownH = computed(() => (boxH.value > 0 && !minimized.value
  ? Math.max(0, Math.min(pipH.value, boxH.value - chromeH.value)) : pipH.value));
const shownCardH = computed(() => chromeH.value + (minimized.value ? 0 : shownH.value));
const shownX = computed(() => (boxW.value > 0
  ? Math.max(0, Math.min(pipX.value, boxW.value - (cardW.value || shownW.value))) : pipX.value));
const shownY = computed(() => (boxH.value > 0
  ? Math.max(0, Math.min(pipY.value, boxH.value - shownCardH.value)) : pipY.value));
function observeSizes() {
  const card = containerRef.value;
  const box = card?.parentElement;
  const head = headRef.value;
  if (!card || !box || !head || typeof ResizeObserver === "undefined") return;
  sizeObserver = new ResizeObserver(() => {
    boxW.value = box.clientWidth;
    boxH.value = box.clientHeight;
    cardW.value = card.offsetWidth;
    chromeH.value = head.offsetHeight + (card.offsetHeight - card.clientHeight);
  });
  sizeObserver.observe(box);
  sizeObserver.observe(card);
  sizeObserver.observe(head);
}

// Compute default bottom-right position
function initPosition() {
  if (pipX.value >= 0 && pipY.value >= 0) return;
  const rect = getContainerRect();
  if (!rect) return;
  pipX.value = rect.width - pipW.value - 12;
  pipY.value = rect.height - pipH.value - 52; // above floatingBar
}

// ─── Stream control (CAM, plan v1–v3; cameraView.ts) ─────────
// The feed is ONE <img> whose src is set and REMOVED imperatively: every
// path that hides the feed — close, minimize, unmount, an error, pagehide —
// runs removeAttribute("src") first, so the browser ends that request (a
// kept multipart request held the gateway's camera open, D3). Every open
// is a fresh request with its own id (the page's nonce + a counter): the
// gateway books it under that id and reports it in /camera/status. The one
// line over the feed comes from cameraView.decideCamera; polls, retries
// and image events of an earlier open are dropped.
const feedRef = ref<HTMLImageElement | null>(null);
const line = ref<string | null>(null);
const pageHidden = ref(false);
const active = computed(() => props.visible && !minimized.value && !pageHidden.value);
const nonce = pageNonce();
let openCount = 0;
interface Open { id: string; url: string; local: LocalState; openedAt: number; loadedAt: number | null; endedFinal: boolean }
let cur: Open | null = null;
/** `asked`: when the poll was sent — this open's own part counts only from
 *  an answer asked after its first load (before it, the gateway may not have
 *  booked the request yet and says `gone`). */
let status: { body: CameraStatus; at: number; asked: number; for: string } | null = null;
let pollSoon = false;        // the first load asks at once: after a poll in flight, the next one now
let session = 0;             // bumps at every start and end: an older session's timers do nothing
let pollTimer: ReturnType<typeof setTimeout> | null = null;
let retryTimer: ReturnType<typeof setTimeout> | null = null;
let poll: AbortController | null = null;
let retryMs = RETRY_START_MS;

function startSession() {
  endSession();
  retryMs = RETRY_START_MS;
  openRequest();
  schedulePoll(0);
}

function endSession() {
  session++;
  endRequest();
  poll?.abort();
  poll = null;
  pollSoon = false;
  if (pollTimer !== null) clearTimeout(pollTimer);
  if (retryTimer !== null) clearTimeout(retryTimer);
  pollTimer = retryTimer = null;
  cur = null;
  status = null;
  line.value = null;
}

function openRequest() {
  const img = feedRef.value;
  if (!img) return;
  openCount++;
  const id = `${nonce}-${openCount}`;
  cur = { id, url: cameraStreamUrl(id), local: "opening", openedAt: performance.now(), loadedAt: null, endedFinal: false };
  img.src = cur.url;
  evaluate();
}

/** End this request NOW: the browser drops a request whose src is gone. */
function endRequest() {
  const img = feedRef.value;
  if (img && img.hasAttribute("src")) img.removeAttribute("src");
}

function ours(): boolean {
  return cur !== null && feedRef.value?.getAttribute("src") === cur.url;
}

function onLoad() {
  if (!ours() || !cur) return;
  if (cur.local === "opening") {
    cur.local = "showing";
    cur.loadedAt = performance.now();
    if (poll) pollSoon = true;
    else schedulePoll(0);
  }
  evaluate();
}

function onError() {
  if (!ours() || !cur) return;
  endRequest();
  cur.local = "error";
  scheduleRetry("retrying");
  evaluate();
}

/** A fresh open after the back-off (1 s doubling to 10 s), bound to this session. */
function scheduleRetry(show: LocalState) {
  if (retryTimer !== null || !cur) return;
  const s = session;
  const delay = retryMs;
  retryMs = nextRetry(retryMs);
  cur.local = show;
  retryTimer = setTimeout(() => {
    retryTimer = null;
    if (s === session) openRequest();
  }, delay);
}

function schedulePoll(ms: number) {
  if (pollTimer !== null) clearTimeout(pollTimer);
  const s = session;
  pollTimer = setTimeout(() => {
    pollTimer = null;
    if (s === session) void runPoll(s);
  }, ms);
}

/** At most ONE status poll in flight, aborted after POLL_TIMEOUT_MS; its
 *  answer counts only for the open it asked about. */
async function runPoll(s: number) {
  if (poll || !cur) return;
  const id = cur.id;
  const asked = performance.now();
  const ctl = new AbortController();
  poll = ctl;
  const timer = setTimeout(() => ctl.abort(), POLL_TIMEOUT_MS);
  let body: CameraStatus | null;
  try {
    body = parseCameraStatus(await fetchCameraStatus(id, ctl.signal));
  } catch {
    body = null;       // safe-silent: a failed poll is an unknown status, shown as such
  } finally {
    clearTimeout(timer);
    if (poll === ctl) poll = null;
  }
  if (s !== session) return;
  if (!cur || cur.id !== id) {     // a late answer for an earlier open: dropped
    schedulePoll(0);
    return;
  }
  status = body ? { body, at: performance.now(), asked, for: id } : null;
  evaluate();
  schedulePoll(pollSoon ? 0 : POLL_MS);
  pollSoon = false;
}

function evaluate() {
  if (!cur) {
    line.value = null;
    return;
  }
  let st: CameraStatus | null = status ? status.body : null;
  // this open's own part only from an answer about it asked after its first load
  if (status && st && (status.for !== cur.id || cur.loadedAt === null || status.asked < cur.loadedAt)) {
    st = { state: st.state, frame_age_s: st.frame_age_s };
  }
  const d = decideCamera({ local: cur.local, openedAt: cur.openedAt, now: performance.now(), status: st,
                           statusAt: status ? status.at : null });
  line.value = d.line;
  if (d.action === "end") {
    endRequest();
    cur.local = "ended";
    cur.endedFinal = true;
    if (retryTimer !== null) clearTimeout(retryTimer);
    retryTimer = null;
  } else if (d.action === "reopen") {
    endRequest();
    scheduleRetry(cur.local === "opening" ? "opening" : "retrying");
  } else if (cur.local === "ended" && cur.endedFinal && d.line === null && st) {
    scheduleRetry("retrying");     // the final state is gone: a fresh open
  } else if (d.line === null && cur.local === "showing") {
    retryMs = RETRY_START_MS;
  }
}

function onPageHide() {
  pageHidden.value = true;
  endSession();
}

function onPageShow(e: PageTransitionEvent) {
  if (e.persisted) pageHidden.value = false;   // back from the bfcache: the watch opens afresh
}

watch(active, (a) => {
  if (a) startSession();
  else endSession();
});

watch(() => props.visible, (vis) => {
  if (vis) initPosition();
});

// ─── SVG overlay computed ────────────────────────────────────
const svgW = computed(() => shownW.value);
const svgH = computed(() => minimized.value ? 0 : shownH.value);
const cx = computed(() => svgW.value / 2);
const cy = computed(() => svgH.value / 2);
const gridLines = computed(() => {
  const max = Math.max(svgW.value, svgH.value);
  return Math.ceil(max / gridSpacing.value);
});

// ─── Drag logic ──────────────────────────────────────────────
let dragStartX = 0;
let dragStartY = 0;
let dragOriginX = 0;
let dragOriginY = 0;

// No NATIVE drag from the card (2026-12-06, camera.spec.ts:324's red): an
// <img> is draggable by default, and under load Chromium started a native
// drag of the feed image during a move of the card — `dragstart` on
// .pipFeed, then `pointercancel`: the card stopped after its first step
// (probe: 6 of 6 under load, 0 alone). The feed is `draggable="false"` and
// the card prevents `dragstart`; its own drags are pointer events.
function onDragStart(e: PointerEvent) {
  if (e.button !== 0) return;
  const target = e.target as HTMLElement;
  target.setPointerCapture(e.pointerId);
  dragStartX = e.clientX;
  dragStartY = e.clientY;
  dragOriginX = shownX.value;   // the place the operator sees, never an off-screen saved one
  dragOriginY = shownY.value;
  layoutGesture = true;
  target.addEventListener("pointermove", onDragMove);
  target.addEventListener("pointerup", onDragEnd);
  // pointercancel (palm rejection, browser gesture takeover) must run the
  // same teardown — otherwise the move/up listeners leak and the layout
  // is never persisted.
  target.addEventListener("pointercancel", onDragEnd);
}

function onDragMove(e: PointerEvent) {
  const rect = getContainerRect();
  if (!rect) return;
  let nx = dragOriginX + (e.clientX - dragStartX);
  let ny = dragOriginY + (e.clientY - dragStartY);
  // Clamp to container
  nx = Math.max(0, Math.min(nx, rect.width - pipW.value));
  ny = Math.max(0, Math.min(ny, rect.height - pipH.value));
  pipX.value = nx;
  pipY.value = ny;
}

function onDragEnd(e: PointerEvent) {
  const target = e.target as HTMLElement;
  // safe-silent: capture is already gone on pointercancel
  try { target.releasePointerCapture(e.pointerId); } catch {}
  target.removeEventListener("pointermove", onDragMove);
  target.removeEventListener("pointerup", onDragEnd);
  target.removeEventListener("pointercancel", onDragEnd);
  layoutGesture = false;
  savePipLayout();
  takeNewest();                     // the gesture's end ends the wait (a save on its way holds it on)
}

// ─── Resize logic ────────────────────────────────────────────
let resizeStartX = 0;
let resizeStartY = 0;
let resizeOriginW = 0;
let resizeOriginH = 0;

function onResizeStart(e: PointerEvent) {
  if (e.button !== 0) return;
  e.stopPropagation();
  const target = e.target as HTMLElement;
  target.setPointerCapture(e.pointerId);
  resizeStartX = e.clientX;
  resizeStartY = e.clientY;
  resizeOriginW = shownW.value;
  resizeOriginH = shownH.value;
  pipX.value = shownX.value;   // a resize keeps the card where it is shown
  pipY.value = shownY.value;
  layoutGesture = true;
  target.addEventListener("pointermove", onResizeMove);
  target.addEventListener("pointerup", onResizeEnd);
  target.addEventListener("pointercancel", onResizeEnd);
}

function onResizeMove(e: PointerEvent) {
  const rect = getContainerRect();
  if (!rect) return;
  let nw = resizeOriginW + (e.clientX - resizeStartX);
  let nh = resizeOriginH + (e.clientY - resizeStartY);
  // Clamp min
  nw = Math.max(MIN_W, nw);
  nh = Math.max(MIN_H, nh);
  // Clamp to container
  nw = Math.min(nw, rect.width - pipX.value);
  nh = Math.min(nh, rect.height - pipY.value - chromeH.value);
  pipW.value = nw;
  pipH.value = nh;
}

function onResizeEnd(e: PointerEvent) {
  const target = e.target as HTMLElement;
  // safe-silent: capture is already gone on pointercancel
  try { target.releasePointerCapture(e.pointerId); } catch {}
  target.removeEventListener("pointermove", onResizeMove);
  target.removeEventListener("pointerup", onResizeEnd);
  target.removeEventListener("pointercancel", onResizeEnd);
  layoutGesture = false;
  savePipLayout();
  takeNewest();                     // the gesture's end ends the wait (a save on its way holds it on)
}

// ─── Persist layout ──────────────────────────────────────────
function savePipLayout() {
  const next = { ...loadCameraDefaults(), pipX: pipX.value, pipY: pipY.value, pipWidth: pipW.value, pipHeight: pipH.value };
  saveCameraDefaults(next);
}

function close() {
  endSession();
  emit("close");
}

function toggleMinimize() {
  if (!minimized.value) endSession();   // minimized ends the stream (D-CAM-3); expanding opens a fresh one
  minimized.value = !minimized.value;
}

onMounted(() => {
  window.addEventListener("pagehide", onPageHide);
  window.addEventListener("pageshow", onPageShow);
  if (props.visible) initPosition();
  if (active.value) startSession();
  observeSizes();
});

onBeforeUnmount(() => {
  sizeObserver?.disconnect();
  window.removeEventListener("pagehide", onPageHide);
  window.removeEventListener("pageshow", onPageShow);
  endSession();
});
</script>

<template>
  <div
    v-show="visible"
    ref="containerRef"
    :data-settings-ready="serverSettingsReady ? '' : undefined"
    class="cameraPip overlay-card"
    @dragstart.prevent
    :style="{
      left: shownX + 'px',
      top: shownY + 'px',
      width: shownW + 'px',
    }"
  >
    <!-- Title bar (drag handle) -->
    <div ref="headRef" class="dialogHeader compact pipDragHandle" @pointerdown="onDragStart">
      <span class="dialogTitle">Camera</span>
      <div class="row-tight">
        <MachineBtn type="windowToggle" @click.stop="toggleMinimize" :aria-label="minimized ? 'Expand camera' : 'Minimize camera'" :title="minimized ? 'Expand camera' : 'Minimize camera'">
          <Maximize2 v-if="minimized" :size="14" /><Minus v-else :size="14" />
        </MachineBtn>
        <MachineBtn type="close" @click.stop="close" aria-label="Close camera" title="Close camera"><X :size="14" /></MachineBtn>
      </div>
    </div>

    <!-- Content area -->
    <div v-show="!minimized" class="pipContent" :style="{ height: shownH + 'px' }">
      <img ref="feedRef" class="pipFeed" :class="{ covered: line !== null }" alt="" draggable="false" @load="onLoad" @error="onError" />
      <div v-if="line !== null" class="pipPlaceholder emptyState" data-camera-line>{{ line }}</div>

      <!-- SVG Overlay -->
      <svg class="pipOverlay" :viewBox="`0 0 ${svgW} ${svgH}`" xmlns="http://www.w3.org/2000/svg">
        <g v-if="showCrosshair" :opacity="overlayOpacity">
          <line :x1="cx" y1="0" :x2="cx" :y2="svgH" :stroke="overlayColor" stroke-width="1" />
          <line x1="0" :y1="cy" :x2="svgW" :y2="cy" :stroke="overlayColor" stroke-width="1" />
        </g>
        <circle v-if="showCircle" :cx="cx" :cy="cy" :r="circleRadius"
                fill="none" :stroke="overlayColor" stroke-width="1" :opacity="overlayOpacity" />
        <g v-if="showGrid" :opacity="overlayOpacity * 0.4">
          <template v-for="i in gridLines" :key="'g'+i">
            <line :x1="cx + i * gridSpacing" y1="0" :x2="cx + i * gridSpacing" :y2="svgH"
                  :stroke="overlayColor" stroke-width="0.5" />
            <line :x1="cx - i * gridSpacing" y1="0" :x2="cx - i * gridSpacing" :y2="svgH"
                  :stroke="overlayColor" stroke-width="0.5" />
            <line x1="0" :y1="cy + i * gridSpacing" :x2="svgW" :y2="cy + i * gridSpacing"
                  :stroke="overlayColor" stroke-width="0.5" />
            <line x1="0" :y1="cy - i * gridSpacing" :x2="svgW" :y2="cy - i * gridSpacing"
                  :stroke="overlayColor" stroke-width="0.5" />
          </template>
        </g>
      </svg>

      <!-- Resize handle -->
      <div class="pipResize" @pointerdown="onResizeStart"></div>
    </div>
  </div>
</template>

<style scoped>
/* Chrome from the global .overlay-card (design wave D9, UI-N100) — the one
   look of every overlay on the viewer; layout only here. */
.cameraPip {
  position: absolute;
  z-index: var(--z-float);
  overflow: hidden;
}

.pipDragHandle {
  cursor: grab;
  touch-action: none;
  user-select: none;
}

.pipDragHandle:active {
  cursor: grabbing;
}


.pipContent {
  position: relative;
  overflow: hidden;
}

.pipFeed {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
  border: none;
}

/* the cover: a frozen last picture never shows as live */
.pipFeed.covered {
  visibility: hidden;
}

.pipPlaceholder {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
}

.pipOverlay {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  border: none;
  outline: none;
}

.pipResize {
  position: absolute;
  bottom: 0;
  right: 0;
  width: 16px;
  height: 16px;
  cursor: nwse-resize;
  touch-action: none;
}

.pipResize::after {
  content: "";
  position: absolute;
  bottom: 4px;
  right: 4px;
  width: 6px;
  height: 6px;
  border-right: 1px solid var(--fg);
  border-bottom: 1px solid var(--fg);
  opacity: var(--opacity-muted);
}
</style>
