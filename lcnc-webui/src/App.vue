<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onMounted, onUnmounted, provide, reactive, ref, shallowRef, watch } from "vue";
import type { CollisionLineQuery } from "./viewer/collisionMarks";
import { applyClientOverlay, applyClientOverlayReasons, PERMISSIONS_KEY, OWNER_PERMISSIONS_KEY, PERMISSION_REASONS_KEY, FIRE_KEY, type Permissions, type PermissionReasons } from "./permissions";
import { simMode } from "./simMode";
import { twpPoseOriented, twpPoseStale, twpDatumStale, fixtureOffDatum, stampAForFixture, poseAbcOf } from "./twpPose";
import { semanticKinsMode } from "./viewer/kins";
import { runLineState, subExecState, resolveCurrentLine } from "./trackHighlight";
import { clearSubfileCache } from "./lcncApi";
import { mainLinesTrusted, type ScrubTrack } from "./viewer/scrubTrack";
import { showBtnHint } from "./btnHint";
import { latestPress, stopOutcomeText } from "./stopOutcome";
import { connectWs, connected, status, send, request, awaitReply, armed, lastReply, viewerGcode, previewOrigin, previewBasisPending, previewDecoding, rflStatus, startAskVoided, runBasis, viewerInit, gcodeContent, gcodeRevision, gcodeTextRevision, gcodeTextSource, gcodeProgramId, gcodeLinesBound, activeProgramId, previewWaitView, lcncError, latency, networkLatency, messages, unreadCount, dismissMessage, clearAllMessages, markMessagesRead, pushMessage, safetyTrip, tripReasonLabel, acknowledgeSafetyTrip, readerStale, safetyChainIncomplete, configWarning, previewLoadError, previewParseError, previewRefusal, previewFailed, previewRefresh, previewRefreshElapsedMs, previewRefreshLabel, previewRefreshPct, serverShuttingDown, statusFresh, sendStop, lastSendRefusal, surfaceMap, compAsk, compUnanswered } from "./lcncWs";
import { mapNotes, measuredZ } from "./surfaceMapView";
import { coverageSaid, useCoverage, useCoverageNotice } from "./surfaceCoverage";
import { statusCurrent, statusValidNow } from "./ws/statusStore";
import { statusStale } from "./statusWatch";
import { statusStopped } from "./ws/statusStore";
// Lazy-load the 3D viewer so Three.js (~866 KB) + troika load as a separate async
// chunk after first paint instead of blocking the initial bundle (P6). The viewerRef
// methods are all `?.`-guarded, so calls during the brief load gap safely no-op.
const ThreeViewer = defineAsyncComponent(() => import("./ThreeViewer.vue"));
import TabPanel from "./TabPanel.vue";
import { simShown } from "./simShown";
import DisplayPart from "./DisplayPart.vue";
import { displayBeat, partsLabel, stoppedParts } from "./displayGuard";
import { isEnabled, isEstop, machineStatus as st, pressResets } from "./machineState";
import GcodePanel from "./GcodePanel.vue";
import SimPanel from "./SimPanel.vue";
import { gCodeWords, mCodeWords } from "./gcodeRefView";
import SafetyStrip from "./SafetyStrip.vue";
import SafetyInfo from "./SafetyInfo.vue";
import MessagesDialog from "./MessagesDialog.vue";
import JogStrip from "./JogStrip.vue";
import StatsDonut from "./StatsDonut.vue";
import SetupStrip from "./SetupStrip.vue";
import TextKeypadStrip from "./TextKeypadStrip.vue";
import SpeedsStrip from "./SpeedsStrip.vue";
import { useOverrideRate } from "./overrideRate";
import SpindleStrip from "./SpindleStrip.vue";
import HelpIcon from "./HelpIcon.vue";
import StartCheckDialog from "./StartCheckDialog.vue";
import { createStartAttempts, VOIDED_WORDS, type Attempt } from "./startAttempt";
import { claimOf, pageCheck, startAction, startHoldKey, startLines, startTitle, START_ASK_HELP,
         type StartAction } from "./startCheck";
import { connKey } from "./connKey";
import SettingsPanel from "./SettingsPanel.vue";
import ToolTablePanel from "./ToolTablePanel.vue";
import ProbePanel from "./ProbePanel.vue";
import { PROBE_VIEWS, PROBE_VIEW_FEATURE, type ProbeView } from "./probeViews";
import MachineSelect from "./MachineSelect.vue";
import OffsetPanel from "./OffsetPanel.vue";
import { m600Events, m600StatsText, parseProbeNotes, parseProbeStops, probeStopWhy, type ProbeStop } from "./viewer/probeStop";
import MachineBtn from "./MachineBtn.vue";
import MacroBar from "./MacroBar.vue";
import MacrosPanel from "./MacrosPanel.vue";
import MoreMenu from "./MoreMenu.vue";
import { NARROW_PANE_PX } from "./sidePaneNarrow";
import { macroBarItems, macroParamUnit, type MacroBarItem } from "./macroBar";
import { macroFolder } from "./macroFiles";
import DialogFrame from "./DialogFrame.vue";
import DetailsPopover from "./DetailsPopover.vue";
import FormField from "./FormField.vue";
import MachineInput from "./MachineInput.vue";
import { highlightGcode } from "./gcodeHighlight";
import { fmtElapsedAs, fmtDuration, fmtDist, fmtSize, fmtProgressTimes, fmtNum, fmtQty, fmtMs, NO_VALUE } from "./format";
import { useRpmPreselect } from "./rpmPreselect";
import { usePreselections } from "./preselections";
import { simView } from "./simPanelStore";
import type { GcodeStats } from "./GcodePanel.vue";
import type { LimitViolation } from "./ws/bulkData";
import { Settings, Mail, MailOpen, PowerOff, Gamepad2, Keyboard, BookOpen, Expand, Shrink, Activity } from "lucide-vue-next";
import GcodeReferenceDialog from "./GcodeReferenceDialog.vue";
import CompAskDialog from "./CompAskDialog.vue";
import { atRest, type CompChoice } from "./compAsk";
import NumberKeypadStrip from "./NumberKeypadStrip.vue";
import FloatingOverlays from "./FloatingOverlays.vue";
import { keypadState } from "./useNumberKeypad";
import { activeKind, openTextSession, closeTextSessionIf, lockTextSessionIf, EDITOR_OWNER, MACRO_EDITOR_OWNER, type TextTarget, returnFocusTo, heldThroughPress, pressHolds } from "./inputSession";
import { measureStripColumn, safetyFoldNeeded } from "./safetyFold";
import { explainAt } from "./gateExplain";
import { loadViewerDefaults, saveViewerDefaults, loadMachineDefaults, loadDisplayDefaults, saveDisplayDefaults, loadGamepadDefaults, loadGamepadDraft, saveGamepadDefaults, settingsVersion, simulationOn, FEATURE_NAMES, type FeatureName, type ThemeMode, type GamepadDefaults, type Layer, type OnTopLayer, type TrackMode, type Projection } from "./defaults";
import { confirmedToolsetter, toolsetterVarMap, TOOLSETTER_JOB_KEY } from "./toolsetterVars";
import { features, featureShown, featureOffReason, featureHeldNote } from "./features";
import { useGamepad } from "./useGamepad";
import { useMediaMql } from "./useMediaMql";
import { useDialogState } from "./useDialogState";
import { useMdiHistory } from "./useMdiHistory";
import { useTouchoffMath } from "./useTouchoffMath";
import { useMacros } from "./useMacros";
import { useKeyboardShortcuts } from "./useKeyboardShortcuts";
import { modalOpen, repointOpeners } from "./modalRegistry";
import { g5xLabel as fixtureLabel } from "./wcs";
import { ACTION_GATES, type StartContext } from "./actionAdmission";
import { noteSimulationAdopted } from "./guidedMarks";
import { setViewerPerfPage } from "./viewerPerf";
import { deviceInfo } from "./defaults";
import { connectionEpoch, onStatusAdopted, statusReceiptOf } from "./ws/statusStore";
import { jogDirectionRefusal, turnRefusal, softLimitBanner, type JointJog, type LimitStateEntry, type MoveOffState } from "./jointJog";
import { forceStopAllJogs, initJogPointerSafety, destroyJogPointerSafety, activeJogKeys } from "./useJogPointers";
import { endAllLeases, liveLeaseIds } from "./jogLease";
import {
  INTERP_IDLE, INTERP_READING, INTERP_PAUSED, INTERP_WAITING,
  TRAJ_MODE_FREE, TRAJ_MODE_TELEOP, TASK_MODE_MANUAL,
  SPINDLE_FORWARD, SPINDLE_REVERSE,
  OPERATOR_DISPLAY,
  OPERATOR_ERROR,
  cooldownFor, isNeverDebounced, viaGamepad, type WsCommand,
} from "./lcnc";
import { shownPreviewInvalid } from "./previewValidity";

const _vd = loadViewerDefaults();
const needsRefresh = ref(false);

// ─── Theme ──────────────────────────────────────────────────────
const themeMode = ref<ThemeMode>(loadDisplayDefaults().theme);
// Reactive OS-level dark preference; isDark depends on it so auto mode
// re-evaluates when the OS flips without any manual reassignment hack.
const isSystemDark = useMediaMql("(prefers-color-scheme: dark)");

function applyTheme(mode: ThemeMode) {
  if (mode === "auto") {
    document.documentElement.removeAttribute("data-theme");
  } else {
    document.documentElement.setAttribute("data-theme", mode);
  }
}

const isDark = computed(() => {
  const m = themeMode.value;
  if (m === "dark" || m === "hc-dark") return true;
  if (m === "light" || m === "hc-light") return false;
  return isSystemDark.value;
});

function setTheme(mode: ThemeMode) {
  themeMode.value = mode;
  applyTheme(mode);
  saveDisplayDefaults({ ...loadDisplayDefaults(), theme: mode });
}

provide("isDark", isDark);
provide("setTheme", setTheme);
provide("themeMode", themeMode);

applyTheme(themeMode.value);

const isDev = import.meta.env.DEV;

// ─── Fullscreen ──────────────────────────────────────────────────
const isFullscreen = ref(!!document.fullscreenElement);
let _fsListenersActive = false;

function toggleFullscreen() {
  if (document.fullscreenElement) {
    document.exitFullscreen();
  } else {
    document.documentElement.requestFullscreen();
  }
}

function onFullscreenChange() {
  isFullscreen.value = !!document.fullscreenElement;
}

// Browsers require a user gesture before requestFullscreen().
// Register one-shot listeners that enter fullscreen on first interaction.
function armStartFullscreen() {
  if (_fsListenersActive || document.fullscreenElement) return;
  _fsListenersActive = true;
  const enterFs = () => {
    document.removeEventListener("pointerdown", enterFs);
    document.removeEventListener("keydown", enterFs);
    _fsListenersActive = false;
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen().catch(e => console.info("[fs] requestFullscreen denied or failed:", e?.message ?? e));
    }
  };
  document.addEventListener("pointerdown", enterFs, { once: true });
  document.addEventListener("keydown", enterFs, { once: true });
}

provide("isFullscreen", isFullscreen);
provide("toggleFullscreen", toggleFullscreen);

// ─── Portrait orientation detection ──────────────────────────
const isPortrait = useMediaMql("(orientation: portrait)");
provide("isPortrait", isPortrait);

// Select-all on focus for number inputs — typing replaces value
function onNumFocus(e: FocusEvent) {
  const t = e.target;
  if (t instanceof HTMLInputElement && t.type === "number") t.select();
}

onMounted(() => {
  connectWs();
  document.addEventListener("focusin", onNumFocus);
  document.addEventListener("fullscreenchange", onFullscreenChange);
  if (loadDisplayDefaults().startFullscreen) armStartFullscreen();
});

watch(lcncError, (newVal, oldVal) => {
  if (oldVal && !newVal) needsRefresh.value = true;
});

function reloadPage() { location.reload(); }

/** ---------- permanent status banner ---------- */
type MachineStateKey = 'disconnected' | 'nostatus' | 'estop' | 'off' | 'unhomed' | 'toolchange' | 'running' | 'paused' | 'idle';

const machineState = computed<MachineStateKey>(() => {
  if (!connected.value || lcncError.value) return 'disconnected';
  // connected, but no status of THIS connection adopted yet (first connect,
  // a reconnect): no machine words at all — "MACHINE OFF" from an empty or
  // the old connection's status was a claim (central Abort, plan v2 §5)
  // … and none from an old one (status truth S2)
  if (!statusCurrent.value) return 'nostatus';
  if (isEstop.value) return 'estop';
  if (!isEnabled.value) return 'off';
  if (!isHomed.value) return 'unhomed';
  if (toolChangeRequested.value) return 'toolchange';
  if (isRunning.value) return 'running';
  if (isPaused.value) return 'paused';
  return 'idle';
});

const STATE_COLORS: Record<MachineStateKey, string> = {
  disconnected: '--state-danger',
  nostatus: '--state-neutral',
  estop: '--state-danger',
  off: '--state-warn',
  unhomed: '--state-warn',
  toolchange: '--state-warn',
  running: '--state-ok',
  paused: '--state-warn',
  idle: '--state-ok',
};
// The trip's reason in words — the same as its message-center entry.
const safetyTripReasonLabel = computed(() => safetyTrip.value ? tripReasonLabel(safetyTrip.value.reason) : '');

// ONE banner line for the machine/system conditions (design wave D1,
// UI-N23/N24/N26): the state and its one recovery verb on the line, the
// "why" in `detail` — shown as the title AND at the top of the message
// center, which a tap on the banner opens (touch has no hover). Two tiers:
// `error` for safety, machine and connection, `warn` for the program, the
// preview and the configuration. A recovery that IS a UI action is a banner
// button (Acknowledge, Reload program, Refresh); the others say what to do.
interface BannerLine { key: string; tier: "error" | "warn"; text: string; detail?: string }
const bannerLine = computed<BannerLine | null>(() => {
  if (safetyTrip.value) return { key: "safety", tier: "error",
    text: `SAFETY TRIPPED (${safetyTripReasonLabel.value}) — Acknowledge, re-Arm if needed, then E-Stop Reset`,
    detail: "The HAL watchdog latched E-Stop. Acknowledge the trip, Arm again if this client lost it, then press E-Stop Reset — in that order." };
  if (safetyChainIncomplete.value) return { key: "safety-chain", tier: "error",
    text: `SAFETY CHAIN INCOMPLETE — ${safetyChainIncomplete.value} — restart the suite`,
    detail: `Safety chain incomplete: ${safetyChainIncomplete.value}. Check HALFILE hallib/lcnc_webui.hal, then restart the suite.` };
  if (serverShuttingDown.value) return { key: "shutdown", tier: "error",
    text: "Server shutting down — start LinuxCNC again to reconnect",
    detail: "The gateway is shutting down with its LinuxCNC session. Start LinuxCNC again; this page reconnects by itself." };
  // (also on a page that never had a status: it has no age — Codex R817 MT-I296)
  if (statusStopped.value && !lcncError.value) return { key: "status-stale", tier: "error",
    text: "Status stopped — restart the suite",
    detail: `The gateway reads no status from LinuxCNC any more (${statusStopped.value.part}: ${statusStopped.value.why}). Nothing but stops is sent. If the machine must stop, press its hardware E-Stop. Then end LinuxCNC on the machine's own PC and start it again: Shut down does not work from here.` };
  if (statusStale.value !== null) return { key: "status-stale", tier: "error",
    text: statusStale.value === 0 ? "Status not confirmed — values not current" : `Status ${statusStale.value} s old — values not current`,
    detail: "The machine's status does not arrive or is not drawn. Nothing but stops is sent until it does. If the machine must stop, press its hardware E-Stop." };
  if (readerStale.value) return { key: "reader-stale", tier: "error",
    text: "HAL reader stale — restart the suite if it persists",
    detail: "The HAL reader has not delivered a snapshot for 2 s — UI values may be out of date. If it persists the LinuxCNC session may have ended: restart the suite." };
  // SL: an unclear move-off or a failed stop says so first; then the first
  // soft-limit state with its amount and the one direction that is open
  const mo = moveOff.value;
  if (mo && (mo.phase === "unclear" || mo.phase === "stop_failed")) return { key: "move-off", tier: "error",
    text: mo.reason,
    detail: "The move-off's end is not proven. Every jog stays closed until Abort (or E-Stop) is confirmed." };
  const slLine = softLimitBanner(limitState.value, linearUnit.value);
  if (slLine) return { key: "soft-limit", tier: "error", text: slLine,
    detail: "Every other jog is closed while an axis is past its soft limit. Hold the open direction: the axis moves just inside its limits and stops." };
  if (jointsBeyondLimit.value.length) return { key: "beyond-limit", tier: "error",
    text: `Joint ${jointsBeyondLimit.value.join(", ")} beyond its soft limit — jog it back inside`,
    detail: "Every other move is refused while a joint sits beyond its soft limit. Jog it back inside — the jog runs in joint mode until it is." };
  // a part of the page that failed (isolation): the rest works on. After
  // what the machine itself needs: none of these parts is what it is operated by
  if (stoppedParts.value.length) return { key: "part-stopped", tier: "error",
    text: `${partsLabel(stoppedParts.value)} stopped — reload the page`,
    detail: `Failed and showing old values: ${stoppedParts.value.join(", ")}. The other parts and the safety keys work.` };
  if (configWarning.value) return { key: "config-warning", tier: "warn",
    text: `Config fallback — ${configWarning.value.reason} — fix the INI, then restart the suite`,
    detail: `The gateway runs on a fallback: ${configWarning.value.reason}. Fix the INI and restart the suite; until then the affected feature shows defaults.` };
  if (previewLoadError.value) return { key: "preview-error", tier: "warn",
    text: "3D preview load failed — reload the program",
    detail: "The viewer could not load the preview payload. Reload the program; restart the suite if it persists." };
  if (previewParseError.value) return { key: "parse-error", tier: "warn",
    text: `Program won't parse — ${previewParseError.value}`,
    detail: `No preview or simulation until it parses — fix the program or load one posted for this machine. ${previewParseError.value}` };
  if (previewFailed.value && !previewRefresh.value) return { key: "preview-failed", tier: "warn",
    text: `Preview stopped — ${previewFailed.value.detail} — reload to retry`,
    detail: `The preview parse of ${previewFailed.value.file} stopped (${previewFailed.value.detail}). It is not tried again until the program, the tool table, the offsets or the limits change, or you reload the program. No preview or simulation until then.` };
  if (previewRefusal.value) return { key: "preview-refused", tier: "warn",
    text: `Preview stopped — ${previewRefusal.value.text}`,
    detail: `The preview runs from the machine's live state (active work offset, kinematics) and stopped here; a run would stop at the same place. No preview or simulation until it parses. ${previewRefusal.value.text}` };
  if (programUnconfirmed.value) {
    const name = programUnconfirmed.value.replace(/\\/g, "/").split("/").pop();
    return { key: "program-unconfirmed", tier: "warn",
      text: `Program not confirmed — ${name} — load it`,
      detail: `The gateway restarted without its record of loading a program. The interpreter has ${programUnconfirmed.value} open — possibly a subroutine. Nothing counts as loaded, previewed or runnable until you load a program.` };
  }
  if (needsRefresh.value) return { key: "refresh", tier: "warn",
    text: "LinuxCNC is back — refresh the page",
    detail: "LinuxCNC reported an error and has recovered. Refresh the page so every panel reloads the machine's current state." };
  return null;
});

// Preview re-parse banner (2026-09-05): elapsed is the client's own clock
// since first sight (statusStore ticks it); the bar never reaches 100 % on
// its own — only the publish ends it. Expected = the gateway's last
// measured publish of that file (or its size estimate), so a second zero
// on the same program gets an honest countdown.
const previewRefreshTimes = computed(() => fmtProgressTimes(previewRefreshElapsedMs.value, previewRefresh.value?.expected_ms));
// Basename only: the banner is one uppercase line — the full path plus the
// "what is stale" tail is what ran it off the right edge (operator,
// 2026-09-12). The tail and the numbers live in the title now.
const previewRefreshFile = computed(() => (previewRefresh.value?.file ?? '').replace(/\\/g, '/').split('/').pop() ?? '');
const previewRefreshTitle = computed(() => {
  const pr = previewRefresh.value;
  if (!pr) return '';
  return `Re-parsing ${pr.file} — ${previewRefreshTimes.value}${pr.queued ? '; another re-parse is queued behind it' : ''}. The toolpath, soft-limit marks, collision check and simulation are stale until it lands. The gateway re-parses whenever an input the preview was built from changes (fixture offsets, rotary pose, kinematics mode, tool length, soft-limit window, the file). Reason: ${pr.reason}. Superseded parses so far: ${pr.superseded}.`;
});

// M1: each failed preview attempt goes into the protocol ONCE (by its
// program and job — a reconnect re-sends the standing failure)
const _loggedPreviewFailures = new Set<string>();
watch(previewFailed, (f) => {
  if (!f) return;
  const id = `${f.programId}:${f.job}`;
  if (_loggedPreviewFailures.has(id)) return;
  _loggedPreviewFailures.add(id);
  pushMessage(OPERATOR_ERROR, `Preview stopped — ${f.file}: ${f.detail}`, "log");
});

const machineStateColor = computed(() => {
  if (safetyTrip.value) return '--state-danger';
  if (safetyChainIncomplete.value) return '--state-danger';
  if (serverShuttingDown.value) return '--state-warn';
  if (readerStale.value) return '--state-warn';
  if (configWarning.value) return '--state-warn';
  if (previewLoadError.value) return '--state-warn';
  if (previewParseError.value) return '--state-warn';
  if (previewRefusal.value) return '--state-warn';
  if (previewFailed.value) return '--state-warn';
  if (programUnconfirmed.value) return '--state-warn';
  if (previewRefresh.value) return '--state-warn';
  return STATE_COLORS[machineState.value];
});

const STATE_LABELS: Record<MachineStateKey, string> = {
  disconnected: 'DISCONNECTED',
  nostatus: 'WAITING FOR MACHINE STATUS',
  estop: 'E-STOP',
  off: 'MACHINE OFF',
  unhomed: 'NOT HOMED',
  toolchange: 'TOOL CHANGE',
  running: 'RUNNING',
  paused: 'PAUSED',
  idle: 'IDLE',
};

const machineStateLabel = computed(() => {
  const label = STATE_LABELS[machineState.value];
  const state = machineState.value;
  if (state === 'disconnected') {
    // With an LCNC error the gateway is up but LinuxCNC is gone — waiting
    // won't fix that; without one the WS retries on its own.
    return lcncError.value
      ? `${label} — ${lcncError.value} — restart the suite to recover`
      : `${label} — reconnecting automatically…`;
  }
  // Distinguish "operator pressed E-Stop" (STAT.estop true) from "HAL chain
  // open while STAT thinks we're cleared" (issue #14). The operator already
  // knows why if STAT.estop is the visible cause; the chain-open subtitle
  // only adds noise in that case.
  if (state === 'estop' && !st.value.estop && safetyChainOpen.value) {
    return `${label} — Safety chain open`;
  }
  if (state === 'running' || state === 'paused') {
    const file = activeFile.value;
    // Normalize Windows-style backslashes (some LinuxCNC builds return them)
    // before basename — same shape as configName at L369.
    const name = file ? file.replace(/\\/g, "/").split('/').pop() : null;
    const parts = [label];
    if (name) parts.push(name);
    if (programElapsed.value != null) parts.push(elapsedDisplay.value);
    // the run's own preview is not on screen: said here too (P2b-F1-3, C4 —
    // the one state decider, also with the simulation off)
    if (previewWaitView.value.banner) parts.push(previewWaitView.value.banner);
    return parts.join('  ·  ');
  }
  if (state === 'toolchange' && toolChangeTool.value != null) {
    return `${label}  ·  T${toolChangeTool.value}`;
  }
  return label;
});

// A running or paused program keeps its run line in the banner (the 5 s
// message line waits) — the banner Abort no longer reads this: it is there
// in every state (central Abort).
const runLineOwnsBanner = computed(() => isRunning.value || isPaused.value);

// ── The banner Abort (central Abort, plan v1 §3 + v2 §4; operator 2026-11-26) ──
// Always rendered, always live, in its own slot at the banner's right end;
// it fires on RELEASE (the click — releaseClick gives a long touch press its
// click) and stops program/MDI, every jog, homing and the spindle (LinuxCNC's
// task abort), also when those controls are scrolled out of view. ONE abort
// per press, nothing else sent. Each press follows ITS request (sendStop):
// the button says what is NOT proven — not sent, no reply, not taken, queued
// without an outcome of its own — and says nothing on a written abort: the
// banner then shows what the controller reports. Only the LATEST press owns
// the answer; an older press's late outcome never replaces it.
const bannerAbortBtn = ref<{ $el?: HTMLElement } | null>(null);
const bannerAbortPresses = latestPress();
async function pressBannerAbort() {
  const press = bannerAbortPresses.begin();
  // never through fire(): the gate is always open and a stop is never
  // debounced (NEVER_DEBOUNCED) — the request is followed to its outcome
  const outcome = await sendStop({ cmd: "abort" });
  if (!bannerAbortPresses.isLatest(press)) return;
  const text = stopOutcomeText(outcome);
  if (text) showBtnHint(() => bannerAbortBtn.value?.$el, text);
}
/** A held Enter or Space repeats; a stop acts once per key press. */
function onStopKeyRepeat(e: KeyboardEvent) {
  if (e.repeat && (e.key === "Enter" || e.key === " ")) e.preventDefault();
}

const bannerFlashMode = computed<'none' | 'pulse' | 'flash'>(() => {
  if (safetyTrip.value) return 'flash';
  const s = machineState.value;
  if (s === 'estop' || s === 'disconnected') return 'flash';
  if (safetyChainIncomplete.value) return 'pulse';
  if (serverShuttingDown.value) return 'pulse';
  if (readerStale.value) return 'pulse';
  if (configWarning.value) return 'pulse';
  if (previewLoadError.value) return 'pulse';
  if (previewParseError.value) return 'pulse';
  if (previewRefusal.value) return 'pulse';
  if (previewFailed.value) return 'pulse';
  if (programUnconfirmed.value) return 'pulse';
  if (previewRefresh.value) return 'pulse';
  // Idle is the resting state: a calm static fill, never a pulse (operator
  // 2026-12-12). Even a compositor-only pulse makes the browser and X draw
  // 60 frames a second: on the machine's N100, idle with the pulse against
  // the machine off without it, ≈ 30 % of a core (renderer 17 → 7 %, GPU
  // 15 → 1 %, X 5 → 0 %).
  if (s === 'unhomed' || s === 'toolchange') return 'pulse';
  return 'none';
});

const bannerMessage = ref<string | null>(null);
const bannerMessageKind = ref(0);
let _bannerMsgTimer: ReturnType<typeof setTimeout> | null = null;

// A new message takes over the status line for 5 s — unless it is a quiet
// protocol entry (design wave D1, UI-N22: a dimmed control's reason is told
// AT the control; a local confirmation does not displace the machine state).
watch(() => messages.value.length, (newLen, oldLen) => {
  if (newLen > oldLen) {
    const msg = messages.value[newLen - 1]!;
    if (msg.quiet) return;
    bannerMessage.value = msg.text;
    bannerMessageKind.value = msg.kind;
    if (_bannerMsgTimer) clearTimeout(_bannerMsgTimer);
    _bannerMsgTimer = setTimeout(() => { bannerMessage.value = null; }, 5000);
  }
});

/** ---------- content tab definitions ---------- */
// The Sim tab follows the switch through simShown (held through a press);
// the simulation's WORK stops at once (ThreeViewer reads simulationOn).
// The Sim tab is there only on a device whose simulation is on (settings
// split package 2): off, it is gone — not dimmed (operator OP2: a cleaner UI).
// A switched-off function's tab is gone too (settings split package 3, OP2):
// Probing while one of its functions is on (probing, surface map — each its
// own procedures, ProbePanel; the toolsetter is a setting: Settings ›
// Toolsetter), Macros with macros. A
// tab the operator is IN when its function goes off stays until it is left
// (`heldTab`, with a note — a draft in it is never lost unasked, SS334-02).
// The surface compensation still ON with the surface map off: its state and
// its OFF stay reachable (SS334-02 — an observed active offset is never
// hidden; turning it off is always admitted). An UNREAD state holds nothing:
// before the first status it painted the Probing tab on every load of a
// device whose three functions were off (feature-switches.spec); unread it
// reads "—" in Offsets, a stale reader is the banner's, and the gateway let
// the switch go off only with the compensation known off.
const probeCompHeld = computed(() => !featureShown.surfaceMap.value && st.value.eoffset_enabled === true);
const probeTabOn = computed(() => featureShown.probing.value || featureShown.surfaceMap.value || probeCompHeld.value);
const tabShown = (id: string) => id === "probe" ? probeTabOn.value : id === "macros" ? featureShown.macros.value : true;
const heldTab = ref<string | null>(null);
const contentTabs = computed(() => [
  { id: "gcode", label: "Program" },
  { id: "mdi", label: "MDI" },
  ...(tabShown("probe") || heldTab.value === "probe" ? [{ id: "probe", label: "Probing" }] : []),
  { id: "offsets", label: "Offsets" },
  { id: "tools", label: "Tools" },
  ...(tabShown("macros") || heldTab.value === "macros" ? [{ id: "macros", label: "Macros" }] : []),
  ...(simShown.value ? [{ id: "sim", label: "Sim" }] : []),
]);

const activeTab = ref("gcode");
/** The held tab's note: what went off, and that it closes once left. */
const heldTabNote = computed(() => heldTab.value === "macros" ? featureHeldNote("macros")
  : heldTab.value === "probe" ? featureHeldNote("probing") : null);
// The Sim tab left while it was shown: the Program tab takes its place (the
// tab list hands the focus over — TabPanel).
watch(simShown, on => { if (!on && activeTab.value === "sim") activeTab.value = "gcode"; });
// The timeline leaves with the simulation too — it is not in the tab list:
// a focus on one of its controls comes to the side pane's navigation, where
// an arrow moves along the tabs (on body it jogs — Codex R339 SS-I05); a
// focus elsewhere stays.
const contentTabPanel = ref<InstanceType<typeof TabPanel> | null>(null);
watch(simShown, on => {
  if (on || !document.activeElement?.closest(".scrubBar")) return;
  void nextTick(() => contentTabPanel.value?.focusNavigation());
}, { flush: "pre" });
// ...and already at the SWITCH: the controls that would start the mode close
// at once while the bar still stands under a press, and a closed control
// drops its focus (Play's explained wrapper replaces the button). A focus
// they held comes to the navigation now — not when the bar leaves, by when
// it is long on body (Codex R341). A focus that stays on an open control of
// the bar (the link, the speed) waits for the bar; a focus set elsewhere meanwhile stays.
// The page's marks (plan guided v2 §1): the simulation as ADOPTED on this
// device (the computed's edge, never the click), and the device and the
// connection for every perf row — passive.
watch(simulationOn, (on, before) => noteSimulationAdopted(on, before === undefined), { immediate: true });
setViewerPerfPage(() => ({ device: deviceInfo.value.id, conn: connectionEpoch() }));
watch(simulationOn, on => {
  if (on || !document.activeElement?.closest(".scrubBar")) return;
  void nextTick(() => {
    const a = document.activeElement;
    if (!a || a === document.body || (a.closest(".scrubBar") && a.matches(":disabled"))) {
      contentTabPanel.value?.focusNavigation();
    }
  });
}, { flush: "pre" });
// Leaving the Macros tab over a draft (a macro file's edit, an earlier
// macro's form) asks first, like the tool editor (package 5): every switch
// goes through here — the tab list and the narrow select.
const macrosPanelRef = ref<InstanceType<typeof MacrosPanel> | null>(null);
const tabLeaveAsk = ref<{ what: string; to: string } | null>(null);
function requestTab(to: string) {
  if (to === activeTab.value) return;
  const what = activeTab.value === "macros" ? macrosPanelRef.value?.unsavedDraft() : null;
  if (what) { tabLeaveAsk.value = { what, to }; return; }
  // the macro editor is a dialog over its tab: an untouched one closes with
  // the tab (it would stand over the next one)
  if (activeTab.value === "macros") macrosPanelRef.value?.discardAll();
  activeTab.value = to;
}
function confirmTabLeave() {
  const ask = tabLeaveAsk.value;
  tabLeaveAsk.value = null;
  if (!ask) return;
  macrosPanelRef.value?.discardAll();
  activeTab.value = ask.to;
}
// Probing's procedure: ProbePanel's grid and, narrow, the select in
// the tab bar (design wave D3).
const probeView = ref<ProbeView>("outside");
// The procedures of the functions switched on (settings split package 3):
// the surface view also while its compensation is still on or unread (its
// OFF stays reachable). The procedure in use when its function goes off
// holds until it is left, with a note (as the tabs do).
const probeViewShown = (v: ProbeView) => v === "surface"
  ? featureShown.surfaceMap.value || probeCompHeld.value
  : featureShown[PROBE_VIEW_FEATURE[v]].value;
const heldProbeView = ref<ProbeView | null>(null);
const probeViews = computed(() => PROBE_VIEWS.filter(v => probeViewShown(v.id) || heldProbeView.value === v.id));
const probeHeldNote = computed(() => heldProbeView.value ? featureHeldNote(PROBE_VIEW_FEATURE[heldProbeView.value]) : null);
// A focused control its switch takes away hands the focus on (Codex R343
// SS-I09) — to a stable place nearby, never BODY, where an arrow jogs: in the
// side pane and the macro bar the side pane's navigation, in the viewer a
// remaining quick control, in a dialog its section navigation. Read before
// the DOM changes (the controls carry `data-feature`); a focus set elsewhere
// by then stays.
function featureFocusLanding(owner: HTMLElement): () => void {
  const dialog = owner.closest<HTMLElement>('[role="dialog"]');
  if (dialog) return () => dialog.querySelector<HTMLElement>('[role="tablist"] [aria-selected="true"]')?.focus();
  if (owner.closest(".viewerPane, .viewerColumn") && !owner.closest(".macroBar")) {
    return () => document.querySelector<HTMLElement>(".viewerQuickGrid button")?.focus();
  }
  return () => contentTabPanel.value?.focusNavigation();
}
watch(() => FEATURE_NAMES.map(f => featureShown[f].value), (now, before) => {
  const gone = FEATURE_NAMES.filter((_, i) => before?.[i] && !now[i]);
  const owner = (document.activeElement as HTMLElement | null)?.closest<HTMLElement>("[data-feature]");
  if (!gone.length || !owner || !gone.includes(owner.dataset.feature as FeatureName)) return;
  const land = featureFocusLanding(owner);
  void nextTick(() => {
    const a = document.activeElement;
    if (a && a !== document.body && a.isConnected) return;
    land();
  });
}, { flush: "pre" });
// The template's switches (top-level refs unwrap there).
const toolsetterShown = featureShown.toolsetter;
const macrosShown = featureShown.macros;

// The side pane below NARROW_PANE_PX of content width is NARROW (DR
// decision 2026-09-24; 430 px since the sixth tab, measured — see
// sidePaneNarrow.ts): the area and the procedure become two selects on one
// row; at 150 % portrait (271 px) tabs left fewer than two form rows of
// content. clientWidth: layout px, the same under the tests' CSS zoom.
const sidePaneEl = ref<HTMLElement | null>(null);
const sideNarrow = ref(false);
let sidePaneRo: ResizeObserver | null = null;
function measureSidePane() {
  const el = sidePaneEl.value;
  if (!el) return;
  const cs = getComputedStyle(el);
  const inner = el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  sideNarrow.value = inner > 0 && inner < NARROW_PANE_PX;
}
onMounted(() => {
  sidePaneRo = new ResizeObserver(measureSidePane);
  if (sidePaneEl.value) sidePaneRo.observe(sidePaneEl.value);
  measureSidePane();
});
onUnmounted(() => sidePaneRo?.disconnect());

const viewerRef = ref<any>(null);

/** ---------- local UI state ---------- */
const connLabel = computed(() => {
  const h = location.hostname;
  return (h === "localhost" || h === "127.0.0.1") ? "local" : h;
});
const busy = ref(false);

// MDI input + send-history navigation. See useMdiHistory.ts.
const {
  mdiText,
  mdiHistory,
  mdiHistoryIndex,
  handleMdiSend,
  clearMdiHistory,
  onMdiKeydown,
  // MDI is a state-changing command: route it through the ONE client path so
  // it carries the permission re-check and the busy latch, like every other
  // `mdi` call site (issue #31 — it was raw here and gated at every other).
} = useMdiHistory({
  fire: (c) => { fire(c, 'ready'); },
  // The line is a draft for every client (button gates BG-05); sending is
  // `ready` — refused, the text stays and the reason shows at the line.
  canSend: () => !!permissions.value.ready,
  refused: () => explainAt(_mdiInputEl(), permissionReasons.value.ready),
  // The send disables the line for the busy latch and drops its focus: the
  // guarded return keeps the shortcut map closed until the line holds focus
  // again (or the operator moved on) — the next keystroke is MDI, never a
  // shortcut (review round 4).
  afterSend: () => returnFocusTo(_mdiInputEl()),
});

// ── Input helpers in the bottom strip (WP8, UI-15) ──
// ONE session (inputSession.ts): the number keypad OR the text/code
// keyboard, owned by one target. The strip is derived from it alone —
// `mdiKeypadActive` / `gcodeEditActive` / `keypadState.open` used to be
// three competing truths (an open number keypad hid the code keyboard even
// with an active text target). The editor still reports `editingChange` for
// the keyboard-shortcut guard (Cycle Start never runs an edited buffer).
const gcodeEditActive = ref(false);
/** The line the Start button names ("Start L3"), reported by the panel. */
const gcodeRunLine = ref<number | null>(null);

// Number keypad swap-in: it replaces the strip sections except the section
// that owns the trigger field (data-strip on each strip component), which
// stays visible so the operator keeps context and can retarget between its
// fields. Sidepanel/dialog triggers have no owning section → only
// SafetyStrip + keypad remain. The text keyboard replaces every section.
const numKeypadOwner = computed(() =>
  keypadState.open
    ? keypadState.trigger?.closest("[data-strip]")?.getAttribute("data-strip") ?? null
    : null
);
// What the strip shows follows the session, except that nothing changes
// under a press (inputSession.ts `heldThroughPress`): a helper closing waits
// until the press has ended — after its click —, a helper another pointer
// opened until every press has had its click. The press lands on the control
// it began on (operator 2026-10-28, safety-during-edit.spec).
const stripLayout = heldThroughPress(
  () => ({ kind: activeKind.value, numOwner: numKeypadOwner.value }),
  (v) => v.kind === null,
);
// The helpers render from the held layout too: a helper whose session ended
// under a press leaves at once (UI-15a) but its PLACE stays — an empty box of
// its laid-out size — and a helper another pointer opened appears only when
// the layout follows (Codex R225: a touch opening MDI hid Setup under the
// mouse still holding G55). Without the place the strip's scroll range
// shrank under the finger and the browser clamped a sideways scroll: G55
// slid 150 px under a 100 ms click (R224 SDE-03). Measured when a RENDERED
// helper leaves, before Vue removes it (a sync watcher in that same task); a
// queued helper was never rendered and owns no place — closing it again
// keeps the shown one's (R226: its missing measurement dropped the keypad's
// place under the held mouse).
const stripEl = ref<HTMLElement | null>(null);
type HelperSlot = "text" | "number";
const slotOf = (k: string | null): HelperSlot | null =>
  k === "code" || k === "text" ? "text" : k === "number" ? "number" : null;
const shownHelper = computed(() => slotOf(activeKind.value));
const heldHelper = computed(() => slotOf(stripLayout.value.kind));
const helperPlace = shallowRef<{ at: HelperSlot; style: { width: string; height: string } } | null>(null);
function measureHelperPlace(at: HelperSlot): typeof helperPlace.value {
  const el = stripEl.value?.querySelector<HTMLElement>(at === "text" ? ".tkStrip" : ".nkStrip");
  if (!el) return null;
  const r = el.getBoundingClientRect();
  const z = (el as HTMLElement & { currentCSSZoom?: number }).currentCSSZoom || 1;   // rects are zoomed, styles are not
  return { at, style: { width: `${r.width / z}px`, height: `${r.height / z}px` } };
}
const renderedHelper = computed(() => (heldHelper.value === shownHelper.value ? heldHelper.value : null));
watch(renderedHelper, (now, before) => {
  if (before === null || now === before || !pressHolds.value) return;
  const place = measureHelperPlace(before);
  if (place) helperPlace.value = place;
}, { flush: "sync" });
watch(pressHolds, (p) => { if (!p) helperPlace.value = null; }, { flush: "sync" });
// The keypad section sits LAST in the strip DOM: with every non-owner
// section hidden, it lands directly right of the owner (or of SafetyStrip)
// without any reordering logic.
function stripVis(section: string): boolean {
  const k = stripLayout.value.kind;
  if (k === "code" || k === "text") return false;
  if (k === "number") return stripLayout.value.numOwner === section;
  return true;
}

// Portrait: the Safety section keeps its machine info while a helper is open
// wherever the column holds the helper with it (safetyFold.ts). Measured in
// the frame after the layout changed (before its paint: no frame shows the
// helper cut off), on a strip or section resize too (a zoom, a page switch).
// An unfold waits for a press like a close — it would move the owner section
// down under the finger.
const safetyFoldNow = ref(false);
let safetyInfoAdds: number | null = null;
let safetyFoldRaf = 0;
const safetyFoldWatched = new WeakSet<Element>();
let safetyFoldRo: ResizeObserver | null = null;
function measureSafetyFold() {
  const strip = stripEl.value;
  if (!strip || !isPortrait.value || stripLayout.value.kind === null) { safetyFoldNow.value = false; return; }
  for (const child of strip.children) if (!safetyFoldWatched.has(child)) { safetyFoldWatched.add(child); safetyFoldRo?.observe(child); }
  const column = measureStripColumn(strip);
  if (column.infoAdds != null) safetyInfoAdds = column.infoAdds;
  safetyFoldNow.value = safetyFoldNeeded(column, safetyInfoAdds);
}
function scheduleSafetyFold() {
  cancelAnimationFrame(safetyFoldRaf);
  safetyFoldRaf = requestAnimationFrame(measureSafetyFold);
}
const safetyCompact = heldThroughPress(() => safetyFoldNow.value, (fold) => !fold);
watch([stripLayout, isPortrait], scheduleSafetyFold);
onMounted(() => {
  safetyFoldRo = new ResizeObserver(scheduleSafetyFold);
  if (stripEl.value) safetyFoldRo.observe(stripEl.value);
});
onUnmounted(() => {
  cancelAnimationFrame(safetyFoldRaf);
  safetyFoldRo?.disconnect();
  safetyFoldRo = null;
});

const mdiInputRef = ref<any>(null);

function _mdiInputEl(): HTMLInputElement | null {
  // MachineInput exposes its <input> (its single root, so `$el` is the
  // same element — the accessor is the explicit API).
  const el = mdiInputRef.value?.inputElement?.() ?? mdiInputRef.value?.$el;
  if (el instanceof HTMLInputElement) return el;
  return el?.querySelector?.("input") ?? null;
}

// The MDI line as a CODE target: its Apply keeps the line and closes the
// keyboard (Send is a hold; only the physical Enter in the line sends at
// once, onMdiKeydown), Clr clears the line; the physical keyboard keeps
// working in parallel.
const MDI_OWNER = "mdi-input";
function mdiTarget(): TextTarget {
  return {
    insert(text) {
      const el = _mdiInputEl();
      const cur = mdiText.value;
      const start = el?.selectionStart ?? cur.length;
      const end = el?.selectionEnd ?? cur.length;
      mdiText.value = cur.slice(0, start) + text + cur.slice(end);
      nextTick(() => { const p = start + text.length; el?.setSelectionRange(p, p); });
    },
    backspace() {
      const el = _mdiInputEl();
      const cur = mdiText.value;
      let start = el?.selectionStart ?? cur.length;
      const end = el?.selectionEnd ?? cur.length;
      if (start === end && start > 0) start -= 1;
      if (start === end) return;
      mdiText.value = cur.slice(0, start) + cur.slice(end);
      nextTick(() => el?.setSelectionRange(start, start));
    },
    // Apply keeps the line and closes the keyboard — it never sends: Send is a
    // HOLD (operator 2026-11-27); a tap on a touch panel is no deliberate send
    // (safe default 2026-12-01, the operator asked; the physical Enter stays
    // instant, onMdiKeydown)
    enter() { const el = _mdiInputEl(); if (closeTextSessionIf(MDI_OWNER, "done")) returnFocusTo(el); },
    clear() { mdiText.value = ""; },
    moveCursor(d) {
      const el = _mdiInputEl();
      if (!el) return;
      const p = Math.max(0, Math.min(mdiText.value.length, (el.selectionStart ?? 0) + d));
      el.setSelectionRange(p, p);
    },
    canConfirm: () => !!permissions.value.ready,
    isVisible: () => { const el = _mdiInputEl(); return !!el && el.offsetParent !== null; },
    focusEl: _mdiInputEl,
  };
}
// The keyboard opens for every client: the line is a draft (BG-05); its
// Apply keeps the line (Send is a hold; the physical Enter sends).
function openMdiSession() {
  openTextSession({ ownerId: MDI_OWNER, kind: "code", context: "MDI", target: mdiTarget(), enterLabel: "Apply" });
}
// Hidden-but-mounted owners (tab switch): the editor's and the MDI line's
// sessions LOCK while their tab is not visible — helper hidden, draft kept.
// A tab switch is never a machine action — but a jog still running (a jog
// key held while a tab is clicked) stops (design wave D3). Only then:
// stopAllJog sends jog_stop per axis whenever jogging is allowed. The main
// tab, the jog strip's page AND the Probing procedure (grid or narrow select) — the procedure used
// to keep jogging until the keyup (implementation review round 4, UI-DI11).
function stopJogOnNavigation() {
  // a stick or a D-pad key held is a lease alone: it counts too
  if (keyboardJogActive.value || activeJogKeys.size > 0 || liveLeaseIds().length > 0) stopAllJog();
}
watch(activeTab, (tab) => {
  lockTextSessionIf(EDITOR_OWNER, tab !== "gcode");
  lockTextSessionIf(MDI_OWNER, tab !== "mdi");
  lockTextSessionIf(MACRO_EDITOR_OWNER, tab !== "macros");
  stopJogOnNavigation();
});
watch(probeView, stopJogOnNavigation);

// Viewer state (initialized from saved defaults, persisted on every change)
const viewerLayers = reactive<Record<Layer, boolean>>({ ..._vd.layers });
const viewerTrackMode = ref<TrackMode>(_vd.trackingMode);
function applyTrackMode(m: TrackMode) {
  viewerTrackMode.value = m;
  viewerRef.value?.setTrackingMode?.(m);
}
/** The viewer's own button: this device's setting, as Settings › 3D Viewer writes it. */
function setTrackMode(m: TrackMode) {
  applyTrackMode(m);
  saveViewerDefaults({ ...loadViewerDefaults(), trackingMode: m });
}
const viewerProjection = ref<Projection>(_vd.projection);

// G-code viewer — gcodeContent is fetched via HTTP by lcncWs on viewer_gcode
const gcodeStats = ref<GcodeStats | null>(null);
// Per-line soft-limit violations from the parse worker. null = unchecked
// (no INI limits, or no program) — distinct from [] = checked clean.
const gcodeViolations = ref<LimitViolation[] | null>(null);
// Why the worker gave no verdict though the INI has limits (VP-I20):
// "start_unknown" — the start tool offset was not known.
const gcodeViolationsReason = ref<string | null>(null);
const gcodeViolationsTotal = ref(0);
const gcodeWorldUnchecked = ref(0);
// Tool measurements the preview cannot predict (M600): the limits are
// validated up to the first only.
const gcodeProbeStops = ref<ProbeStop[]>([]);
// Every measurement of the routine in order, with its call line where
// verified — the stats list them all; the Simulation tab puts a note only
// on a verified call's row (Codex R105 VP-I63). Empty: no routine.
const gcodeM600Text = ref("");
// Kins-flip honesty counts from the parse worker: flips no twin could
// resolve (segments keep phantom geometry) and frame-relabel CARRY spans
// (geometry corrected under an assumption canon replay cannot verify —
// "axis held" vs "commanded to the stale value"). Both ride the wire;
// shipping a count nobody displays is the delivery gap the review found.
const gcodeKinsUnresolved = ref(0);
const gcodeKinsCarrySpans = ref(0);
const kinsFlipStatus = computed(() => {
  const u = gcodeKinsUnresolved.value, cs = gcodeKinsCarrySpans.value;
  if (!u && !cs) return null;
  const parts: string[] = [];
  if (u) parts.push(`${u} flip${u === 1 ? "" : "s"} unresolved`);
  if (cs) parts.push(`${cs} relabel-carry span${cs === 1 ? "" : "s"} estimated`);
  return { cls: u ? "warn" : "muted", text: parts.join(" · ") };
});
// Called external subs with no WEBUI_SUB markers (W3 P5): their motion's
// line numbers collide with the main file's — one info-tier stats hint,
// no per-point behavior change (markers are the only trust mechanism).
const gcodeUnmarkedSubs = ref<string[]>([]);
// Load-time lint: the kins type the program's last switch leaves in effect
// (null = the program never switches; 0 = restored before M2).
const gcodeKinsEnd = ref<number | null>(null);
// The FRAME the program's last kinematics marker leaves in effect — null when
// no program/marker, 0 when it ends in identity (nothing to restore). Raw
// type 0 is NOT identity on every family (R-01), so the stats row asks the
// family, like the viewer's own warning does.
const gcodeKinsEndMode = computed<number | null>(() =>
  gcodeKinsEnd.value == null ? 0 : semanticKinsMode(gcodeKinsEnd.value, viewerInit.value?.kins));
// Soft-limit stats row: identity-check result plus the honest TCP hole —
// world segments with no kins twin are NOT validated and must never read
// as "OK" (unchecked ≠ clean).
const softLimitStatus = computed(() => {
  if (gcodeViolations.value === null)
    return gcodeViolationsReason.value === "start_unknown"
      ? { cls: "warn", text: "Not validated (start tool offset unknown)" }
      : { cls: "muted", text: "Not validated (no INI limits)" };
  const parts: string[] = [];
  const n = gcodeViolationsTotal.value;
  if (n) parts.push(`${n} violation${n === 1 ? "" : "s"}`);
  const w = gcodeWorldUnchecked.value;
  if (w) parts.push(`${w} TCP segment${w === 1 ? "" : "s"} not validated`);
  // M600: nothing after a tool measurement the preview cannot predict
  const stop = gcodeProbeStops.value[0];
  if (stop) parts.push(stop.reason === "position_read"
    ? `not validated after the position read (${probeStopWhy(stop)})`
    : `not validated after the tool measurement (${probeStopWhy(stop)})`);
  return parts.length ? { cls: "warn", text: parts.join(" · ") }
                      : { cls: "ok", text: "OK" };
});
// Source line at the viewer's scrub position (null = not scrubbing).
const scrubLine = ref<number | null>(null);
// The simulation at the program's beginning (P6-b F11): the viewer's start
// number, a new one per arrival there; null = not there. GcodePanel gets it
// under the text/preview identity alone (`gcodeLinesBound`): the start maps
// no motion to a line (the top of the text on screen), so a distrust of the
// motion's lines (`linesUntrusted`) does not hold it back (Codex R458
// MT-I33) — the scrub LINE keeps that gate.
const scrubStart = ref<number | null>(null);
// Back to start where position 0 is a first point (a track without an entry
// move — Codex R458 MT-I32): the viewer's press number; null = no such press.
// Passed as it is: the press carries no line — the line it brings back into
// view is the scrub line, under the scrub line's gate.
const scrubBack = ref<number | null>(null);
// Source lines with collision hits from the viewer's sweep (null = none run).
// the code panel's collision mark per line (a query, step 4 package 2 plan 4.2)
const collisionLines = shallowRef<CollisionLineQuery | null>(null);

// Donut chart (distance breakdown) lives in StatsDonut.vue.

/** ---------- status helpers ---------- */
// `st`, isEstop, isEnabled: machineState.ts (the safety keys read them there too)
const connectedClients = computed<{ip: string, armed: boolean}[]>(() => status.value?.clients ?? []);

// The switches' holds (settings split package 3) — here, below `st`, which
// the surface hold reads (a watch reads its source at once). The tab in use
// when its function went off holds; any other one leaves.
// The tab in use when its function went off holds; any other one leaves.
watch(() => [tabShown("probe"), tabShown("macros")], () => {
  for (const id of ["probe", "macros"]) {
    if (!tabShown(id) && activeTab.value === id) heldTab.value = id;
  }
  if (heldTab.value && tabShown(heldTab.value)) heldTab.value = null;
});
watch(activeTab, id => { if (heldTab.value && heldTab.value !== id) heldTab.value = null; });
watch(() => PROBE_VIEWS.map(v => probeViewShown(v.id)), () => {
  if (!probeViewShown(probeView.value) && activeTab.value === "probe") heldProbeView.value = probeView.value;
  if (heldProbeView.value && probeViewShown(heldProbeView.value)) heldProbeView.value = null;
});
watch([probeView, activeTab], ([v, tab]) => {
  if (heldProbeView.value && (heldProbeView.value !== v || tab !== "probe")) heldProbeView.value = null;
});
// A procedure that is not there is never the chosen one.
watch(probeViews, list => {
  if (list.length && !list.some(v => v.id === probeView.value)) probeView.value = list[0]!.id;
}, { immediate: true });

// INI/static machine config — delivered once in viewer_init, not per-tick.
const ini = computed<Record<string, any>>(() => viewerInit.value?.ini_config ?? {});
// Jogging before homing (package E): the machine's declaration (jointJog.ts).
const jointJog = computed<JointJog | null>(() => ini.value.joint_jog ?? null);
// SL (plan SL v1–v5): the soft-limit states and the move-off record — an
// older gateway sends neither (none); `null` limit_state is UNKNOWN (closes).
const limitState = computed<LimitStateEntry[] | null>(() => {
  const v = st.value.limit_state;
  return v === undefined ? [] : (v as LimitStateEntry[] | null);
});
const moveOff = computed<MoveOffState | null>(() => (st.value.move_off as MoveOffState | null | undefined) ?? null);
// ONE admission per jog start — its axis AND direction — for the strip, the
// keyboard and the gamepad (BG-10; SL). isHomed is read at call time
// (declared below).
function axisJogRefusal(axis: number, sign: number): string | null {
  return jogDirectionRefusal(jointJog.value, isHomed.value, limitState.value, moveOff.value, axis, sign)
    ?? turnRefusal(axes.value, axis, st.value.tilt_refusal);
}

// LinuxCNC config name from INI path (e.g. "/home/cnc/.../my-mill/my-mill.ini" → "my-mill")
const configName = computed(() => {
  const iniFile = ini.value.ini_filename;
  if (!iniFile) return null;
  const parts = iniFile.replace(/\\/g, "/").split("/");
  // Use parent folder name (the config directory)
  return parts.length >= 2 ? parts[parts.length - 2] : parts[parts.length - 1];
});

// the header pill's words never change with an error (its colour does): a
// wider label re-wrapped the narrow header and moved the banner (central Abort)
const lcncLabel = computed(() => configName.value ?? "LCNC: -");
// ...and its words change only between presses (Codex R525 MT-I65): the
// first configuration (and a reconnect to another one) arrives at any time,
// the always-operable Abort may be held then, and a longer name wraps the
// narrow header — 16 px under a held mouse at 556 px. The name waits until
// every press has had its click (heldThroughPress), then lands.
const lcncLabelShown = heldThroughPress(() => lcncLabel.value, () => false);

// HAL safety chain (iocontrol.0.emc-enable-in) is the *truth* about whether the
// machine can move; STAT.estop / STAT.enabled go through iocontrol's edge-
// triggered NML pump and can lie when the chain was already LOW at command
// time (issue #14). `=== false` (not falsy) so reader-stale (null/undefined)
// is treated as "unknown" and falls back to STAT, matching backend semantics.
// estop/enabled "merged truth" (issue #14) is computed ONCE on the backend
// (_policy_state_from_payload) and broadcast as is_estop/is_enabled; the banner
// and DRO consume it here (review #5). safetyChainOpen stays local — it's the
// raw chain pin, used only for the "safety chain open" banner text.
const safetyChainOpen = computed(() => st.value.emc_enable_in === false);



/** DRO: work/machine */
const workPos = computed<number[]>(() => {
  const data = st.value ?? {};
  return Array.isArray(data.work_pos) ? data.work_pos : [];
});

const activeFile = computed<string | null>(() => {
  return st.value?.active_file || null;
});
/** After a gateway restart without its load record: the interpreter's open
 *  file, named but not loaded (Codex R16 XZ-08). */
const programUnconfirmed = computed<string | null>(() => {
  const f = st.value?.program_unconfirmed;
  return typeof f === "string" && f ? f : null;
});

/** True when the parse found that this program's motion carries line numbers
 *  from a called subroutine or a remap (gateway_util.check_line_attribution).
 *  Those collide with the main file's numbering and cannot be repaired: a
 *  queued motion carries no file identity, and `call_level` tracks where the
 *  interpreter is READING (which runs ahead and is usually back at 0 while the
 *  sub's motion executes), so it cannot qualify `motion_line` either. */
const linesUntrusted = computed<boolean>(
  () => !!viewerGcode.value?.lines_untrusted);
const linesUntrustedReason = computed<string>(
  () => viewerGcode.value?.lines_untrusted_reason || "");

// W5: the set of main-file lines the track's per-point trust vouches for —
// the only lines a live motion_line value may ever display as (motion ids
// carry no file identity; see trackHighlight.resolveCurrentLine).
const trustedLines = computed<Uint8Array | null>(() => {
  const t = (viewerGcode.value as { scrubTrack?: ScrubTrack | null } | null)?.scrubTrack;
  return t ? mainLinesTrusted(t) : null;
});
const currentLine = computed<number | null>(() => resolveCurrentLine({
  rls: runLineState.value,
  running: interpState.value !== INTERP_IDLE,
  motionLine: st.value?.motion_line,
  linesUntrusted: linesUntrusted.value,
  trustedLines: trustedLines.value,
}));
/** Marked-subroutine name at the playhead (W2 P6) — GcodePanel shows
 *  "▶ in subroutine (name)" instead of a line highlight. */
const runSubName = computed<string | null>(() => runLineState.value?.subName ?? null);

/** ---------- permissions (arming + machine state) ---------- */


/** Centralized permissions — single source of truth for all button enable/disable.
 *  Memoized: returns the same object reference when values haven't changed,
 *  so child components using usePermissions() don't re-render on every status update. */
let _prevPerms: Permissions | null = null;
// The machine's permission classes as THIS connection's adopted status has
// them — none before it (central Abort, plan v2 §5 / Codex R506): every
// machine gate closed, `always`, arming and the Abort open, never the old
// connection's classes after a reconnect.
const machinePermissions = computed(() => (statusFresh.value ? st.value.permissions : undefined));
const machinePermissionReasons = computed(() => (statusFresh.value ? st.value.permission_reasons : undefined));
/** The status shown is old: the gates judged from it close, the stops open.
 *  Before the first status and without LinuxCNC there are no classes at all. */
const statusOld = computed(() => statusFresh.value && !lcncError.value && !statusCurrent.value);
const permissions = computed(() => {
  // Policy lives on the backend now (issue #19): consume the broadcast
  // permission classes and overlay only the client-local armed + busy terms.
  const next = applyClientOverlay(machinePermissions.value, armed.value, busy.value, simMode.value, statusOld.value);
  const keys = Object.keys(next) as (keyof typeof next)[];
  if (_prevPerms && keys.every(k => _prevPerms![k] === next[k])) return _prevPerms;
  _prevPerms = next;
  return next;
});
provide(PERMISSIONS_KEY, permissions);
// The same gates WITHOUT the busy debounce — what an input OWNER's context
// (MachineInput, OffsetPanel cells) lives by: a real backend revocation ends
// it even inside the latch, the latch alone never does (review round 3,
// UI-I05). Memoized like `permissions`.
let _prevOwnerPerms: Permissions | null = null;
const ownerPermissions = computed(() => {
  const next = applyClientOverlay(machinePermissions.value, armed.value, false, simMode.value);
  const keys = Object.keys(next) as (keyof typeof next)[];
  if (_prevOwnerPerms && keys.every(k => _prevOwnerPerms![k] === next[k])) return _prevOwnerPerms;
  _prevOwnerPerms = next;
  return next;
});
provide(OWNER_PERMISSIONS_KEY, ownerPermissions);
// MachineBtn shows "Busy — try again" at the control when this latch would
// drop its click (fire()); read-only for children.
provide("busy", busy);
// Why each closed gate is closed (U-06): the backend's reasons under the
// client-local overlay's own — what a dimmed control shows on hover and
// says on tap (MachineBtn), and what fire() reports when it drops a send.
const permissionReasons = computed<PermissionReasons>(() =>
  applyClientOverlayReasons(machinePermissionReasons.value, armed.value, busy.value, simMode.value, machinePermissions.value, statusOld.value));
provide(PERMISSION_REASONS_KEY, permissionReasons);

// Provide a probing flag so catalog-aware MachineBtn instances with
// `whileProbing: true` self-disable while a probe op is in flight. Replaces
// ~14 inline `:disabled="probing"` props that were scattered across panels.
const isProbing = computed(() => !!st.value.probing);
provide("probing", isProbing);

const isHomed = computed(() => {
  const h = st.value.homed;
  if (Array.isArray(h)) return h.every(Boolean);
  return !!h;
});

const motionMode = computed(() => st.value.motion_mode ?? TRAJ_MODE_FREE);
// Live switchkins type as a clean int (null = no switchable kins on this
// machine / not sampled — the kins-mode surfaces hide themselves then).
const liveKinsType = computed<number | null>(() => {
  const k = st.value.kins_type;
  return k == null ? null : Math.round(Number(k));
});
// The FRAME that raw type means on this machine's kins family — 0 Machine,
// 1 TCP, 2 Plane (viewer/kins.semanticKinsMode, the client twin of the
// gateway's semantic_kins). Raw numbers are family-dependent: on an
// xyzac-trt without `sparm=identityfirst` raw 0 is the WORLD kins, so a
// selector bound to raw names the frame wrongly (R-01). Everything the
// operator SEES uses this; the touch-off `expect` payload keeps the raw
// type, which is what the gateway compares against its own pin.
const kinsMode = computed<number | null>(() =>
  semanticKinsMode(liveKinsType.value, viewerInit.value?.kins));
// TWP capability: this machine runs the TWP remap stack — twin of the
// gateway's _twp_capable (the shipped xyzacb-trsrn config IS the stack). A
// switchable-but-TWP-less machine (a TCP trunnion) keeps the kins-frame
// selector but never the Plane frame, the Capture/Orient/Clear row or the
// reserved G59 rows (TWP-08b, review 2026-09-14).
const twpCapable = computed<boolean>(() => viewerInit.value?.kins?.type === "xyzacb-trsrn");
// TWP plane staleness: the A rotary is a WORK-side table, so rotating it after
// the plane was defined/oriented leaves the stored frame pointing at where the
// face USED to be. One predicate (twpPose.ts), two surfaces — the kins chip
// here via prop, the plane overlay inside ThreeViewer.
const twpStale = computed(() =>
  twpPoseStale(poseAbcOf(st.value), st.value.rotary_abc, st.value.twp_defined),
);
// The datum moved AFTER the plane was defined: the remap's saved_work_offset
// snapshot (echoed as twp_datum) no longer matches the live G54 row, so the
// plane overlay and the NEXT ORIENT still use the old datum. Honest surface
// only — the snapshot semantics are deliberate upstream behavior.
const twpDatumMoved = computed(() =>
  twpDatumStale(st.value.wcs_table?.[0] as { x?: number; y?: number; z?: number } | undefined,
    st.value.twp_datum, st.value.twp_defined, stampAForFixture(st.value.wcs_prov_a, st.value.wcs_prov_open, 1)),
);
// Identity-kins fixture off the part: the ACTIVE fixture's W1 stamp A vs the
// live table A (twpPose.fixtureOffDatum — the Machine-mode mirror of twpStale).
// Same chip/HUD derivation as the other flags via kinsModeChip.
const twpOffDatum = computed(() =>
  // Semantic mode: "is this identity kinematics" is the question, not "is
  // the raw pin 0" (R-01).
  fixtureOffDatum(kinsMode.value, stampAForFixture(st.value.wcs_prov_a, st.value.wcs_prov_open, st.value.g5x_index),
    st.value.rotary_abc?.[0]),
);
// A head solve exists (G53.x / Orient ran this session): the pose stamp is
// above the remap's "no orient yet" sentinel. Gates the Plane jog frame —
// a bare M430 before any orient jogs on whatever the kins pins last held.
const twpOriented = computed(() => twpPoseOriented(poseAbcOf(st.value), st.value.twp_defined));
// Kinematics-frame selector (JogStrip): M428 restores identity, M429 enters
// TCP (world XYZ = the table-riding work frame: jog A and the tool tip stays
// on the workpiece, the kins re-solving XYZ — the Heidenhain 3D-ROT-style
// tracking the operator asked for), M430 enters TOOL/plane kins. Switchkins
// preserves joint positions, so the switch itself moves nothing; `ready`
// (idle + homed) makes it a safe stationary relabel. Sent as the TYPED
// `set_kins_mode` command (TWP-04): the Plane frame has a backend admission
// rule — a plane defined AND the head still aligned with it (the A/B/C
// orient stamp vs the live rotaries) — which the `planeFrame` permission
// mirrors for the radio's dimming.
function setKinsMode(t: number): string | null {
  if (t !== 0 && t !== 1 && t !== 2) return null;
  return fire({ cmd: "set_kins_mode", mode: t }, t === 2 ? "planeFrame" : "ready");
}
// Task mode (the strip's Mode group): its req_id back to the group. The
// gate per target (button gates BG-04): MANUAL modeManual, MDI / AUTO
// modeCoord — the gateway re-checks the same rule.
// `again`: Manual chosen once more to clear a controller error — a job of its
// own the gateway sends only while it still finds exactly that (3b-2 A).
function setTaskMode(m: number, again = false): string | null {
  if (again) return m === TASK_MODE_MANUAL ? fire({ cmd: "set_mode", mode: m, reselect: true }, "modeManual") : null;
  return fire({ cmd: "set_mode", mode: m }, m === TASK_MODE_MANUAL ? "modeManual" : "modeCoord");
}
// TWP re-orient: re-solve the head at the CURRENT table pose. Unlike the
// jog-frame switch above this MOVES the rotaries, hence the probe tier.
// Same MDI channel the switchkins remaps use; the o-sub carries the whole
// sequence so a failure aborts as one action and surfaces on the error
// channel like any other MDI. Q1 inside tells g53x_core this is a re-orient,
// so the "TWP already active" refusal is skipped rather than raced.
function twpReorient() {
  fire({ cmd: "mdi", text: "o<twp_reorient> call" }, "probe");
}
// Capture plane (workflow 2, one button): typed command — the gateway
// re-checks twp_capture_check server-side and surfaces the refusal reason;
// the o-sub samples the tip itself after its own sync (no poll race here).
function twpCapture() {
  fire({ cmd: "twp_capture" }, "twpCapture");
}
// Clear plane: plain G69 like the other TWP MDI verbs — idempotent,
// guardless, moves nothing (stationary relabel → ready tier).
function twpClear() {
  fire({ cmd: "mdi", text: "G69" }, "ready");
}
const isTeleop = computed(() => motionMode.value === TRAJ_MODE_TELEOP);

const interpState = computed(() => st.value.interp_state ?? INTERP_IDLE);
const isPaused = computed(() => st.value.paused ?? interpState.value === INTERP_PAUSED);
const isRunning = computed(() => !isPaused.value && (interpState.value === INTERP_READING || interpState.value === INTERP_WAITING));

/** ---------- program elapsed timer ----------
 * Server-authoritative: gateway tracks the anchor across pause/resume and
 * broadcasts the accumulated elapsed time each status tick. Mid-program
 * reconnects see the true value because the first status snapshot already
 * carries it. */
const programElapsed = computed(() => {
  const ms = st.value.program_elapsed_ms;
  // Absent ≠ zero: a synthetic 00:00 would read as "just started" when the
  // field simply hasn't been delivered. Render honest-absent instead.
  return ms == null ? null : Math.floor(ms / 1000);
});
// in the loaded program's form ("0:12:34" for a 2 h program): the readout
// keeps one width through the run, like the scrub bar's (operator 2026-10-31)
// — the bar's ONE form for the program (simView.timeForm, its entry move
// included; Codex R237 SP-02), the estimate where the bar has none
const elapsedDisplay = computed(() => programElapsed.value == null ? "--:--"
  : fmtElapsedAs(programElapsed.value, Math.max(simView.timeForm, Math.floor(gcodeStats.value?.totalTime ?? 0))));

/** ---------- system clock ---------- */
const clockTime = ref('');
/** The clock's widest forms: its text with each figure in every place (and
 *  both day halves where the locale shows one) — hidden sizers, so the pill
 *  keeps one width (central Abort: nothing above the banner moves). */
const clockSizers = computed(() => {
  const t = clockTime.value;
  const halves = /\b(AM|PM)\b/.test(t) ? [t.replace(/\b(AM|PM)\b/, "AM"), t.replace(/\b(AM|PM)\b/, "PM")] : [t];
  return [...new Set(halves.flatMap(h => "0123456789".split("").map(d => h.replace(/\d/g, d))))];
});
let _clockHandle: ReturnType<typeof setInterval> | null = null;
function _updateClock() {
  const now = new Date();
  clockTime.value = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}
_updateClock();
_clockHandle = setInterval(_updateClock, 1000);
onUnmounted(() => { if (_clockHandle) clearInterval(_clockHandle); });

/** ---------- display helpers for machine states ---------- */
// G5x work coordinate system (G54, G55, etc.) — one source: wcs.ts.
const g5xLabel = computed(() => fixtureLabel(st.value.g5x_index));

/** The loaded program against the map the switch-on dialog is about — and,
 *  while the compensation is on, against the one it works with (one message). */
const compCover = useCoverage(() => compMap.value);
useCoverageNotice();
function switchComp() {
  if (compConfirmPending.value) coverageSaid(compMap.value, compCover.value);
  confirmCompToggle();
}
/** What the switch-on dialog says of the map: only what changed since its scan. */
const compMapNotes = computed(() => {
  if (!compMap.value) return [];
  const z = st.value.g5x_offset?.[2], g92 = st.value.g92_offset?.[2];
  return mapNotes(compMap.value, { fixture: st.value.g5x_index ?? null, zeroZ: z == null || g92 == null ? null : z + g92, cover: compCover.value }, linearUnit.value);
});

// Override values (raw 0.0-2.0 scale). Returns null until status delivers a
// real value — never synthesise a default. The watchers below guard with
// Number.isFinite so null never writes to the local slider state, and the
// override sliders stay disabled until the first real value arrives. Without
// this, a cold-start tab would show a synthesised 100% and a user drag
// would send a set_*_override based on a value the machine never reported.
const feedOverrideValue = computed<number | null>(() => {
  const val = st.value.feed_override;
  return (val != null && Number.isFinite(val)) ? val : null;
});
const spindleOverrideValue = computed<number | null>(() => {
  const val = st.value.spindle_override;
  return (val != null && Number.isFinite(val)) ? val : null;
});
const rapidOverrideValue = computed<number | null>(() => {
  const val = st.value.rapid_override;
  return (val != null && Number.isFinite(val)) ? val : null;
});
// `*_enabled === true` (not `!== false`) so missing data → disabled, not enabled.
const feedOvrEnabled = computed(() =>
  feedOverrideValue.value !== null && st.value.feed_override_enabled === true
);
const spindleOvrEnabled = computed(() =>
  spindleOverrideValue.value !== null && st.value.spindle_override_enabled === true
);
const rapidOvrAvailable = computed(() => rapidOverrideValue.value !== null);
// Why a locked override row is locked (Codex R729 MT-I187, R730 MT-I189):
// from the RAW status value and its flag, never the shown (pending) value.
// "Off" — with its way back — only for a reported value whose flag reads
// false; a missing value or an unread flag is said as not read.
const feedOvrReason = computed(() =>
  feedOverrideValue.value === null || typeof st.value.feed_override_enabled !== "boolean"
    ? "Feed override not read yet — wait for the status"
    : "Feed override off (M49/M50 P0) — M48 or M50 turns it on");
const spindleOvrReason = computed(() =>
  spindleOverrideValue.value === null || typeof st.value.spindle_override_enabled !== "boolean"
    ? "Spindle override not read yet — wait for the status"
    : "Spindle override off (M49/M51 P0) — M48 or M51 turns it on");
const RAPID_OVR_REASON = "Rapid override not read yet — wait for the status";

const taskMode = computed(() => st.value.task_mode ?? 0);
const controllerError = computed<boolean | null>(() => st.value.controller_error ?? null);
const activeGWords = computed(() => gCodeWords(st.value.gcodes));
const activeMWords = computed(() => mCodeWords(st.value.mcodes));
const activeGcodes = computed(() => activeGWords.value.join(" "));
const activeMcodes = computed(() => activeMWords.value.join(" "));
// the reference's "Active now" (the strip's codes block opens it) — derived
// from the two STRINGS, so a status packet that leaves the codes as they were
// hands the reference the SAME array (a computed whose value is unchanged
// triggers nothing): a new one per packet re-rendered the open dialog 5–30
// times a second, and every re-render rewrote its <option>s (operator
// 2026-10-04, Firefox: the open group list flickered / dropped the choice)
const activeCodeWords = computed(() => `${activeGcodes.value} ${activeMcodes.value}`.split(" ").filter(Boolean));

// Tool change dialog (global — tool changes can happen from any context)
const toolChangeRequested = computed(() => !!st.value.tool_change_requested);
const toolChangeTool = computed(() => st.value.tool_change_tool ?? null);
// The pending request's identity (button gates BG-17, Codex R205): the
// confirmation names it, and the Confirm button is rebuilt for every new
// request — a press begun on one request never confirms the next.
const toolChangeSeq = computed<number | null>(() => st.value.tool_change_seq ?? null);
const toolChangeConfirmKey = computed(() => `${toolChangeSeq.value}:${toolChangeTool.value}:${simMode.value}:${connected.value}`);
// Confirm exactly once per request (UI-05): `confirmSent` holds the req_id
// of the confirm that actually went out (fire() returns null when nothing
// was sent — never a pending). It clears when the request ends, when the
// gateway refuses it (retry allowed), on disconnect and when the request is
// replaced by another tool's. Gate `toolChangeConfirm`: armed and a FRESH
// pending request, closed in simulation (button gates BG-17) — the change
// happens mid-program, never at idle/ready.
const confirmSent = ref<string | null>(null);
/** How long a confirmation waits for its reply (a HAL write — quick). */
const CONFIRM_REPLY_MS = 30_000;
const CONFIRM_NO_REPLY = "No reply — outcome unknown";
function confirmToolChange() {
  if (!toolChangeRequested.value || confirmSent.value) return;
  const seq = toolChangeSeq.value;
  confirmRefusal.value = null;
  const id = fire({ cmd: "confirm_tool_change", ...(seq != null ? { request: seq } : {}) }, 'toolChangeConfirm');
  if (!id) return;
  confirmSent.value = id;
  // ITS reply, by req_id (#28 — a map, not a watch on lastReply): a refusal
  // gives the button back and says why in the dialog; NO reply says so too
  // (Codex R366 VM-I12) and keeps the confirmation standing — a timeout
  // proves no refusal: no second confirmation, no repeat. A confirmation the
  // request or the connection ended meanwhile is not labelled late.
  void awaitReply(id, CONFIRM_REPLY_MS).then((r) => {
    if (confirmSent.value !== id) return;
    if (r && r.ok === false) {
      confirmSent.value = null;
      confirmRefusal.value = r.error ?? "Confirmation refused";
    } else if (!r) {
      confirmRefusal.value = CONFIRM_NO_REPLY;
    }
  });
}
watch(toolChangeRequested, (req) => { if (!req) { confirmSent.value = null; confirmRefusal.value = null; } });
// A confirmation the gateway refused or could not deliver says so IN the
// dialog (button gates BG-20): the button is back, a deliberate press tries
// again — bound to the same request.
const confirmRefusal = ref<string | null>(null);
watch([toolChangeSeq, toolChangeTool], () => { confirmSent.value = null; confirmRefusal.value = null; });
watch(connected, (c) => { if (!c) confirmSent.value = null; });


/** Longer than the gateway waits for the machine to show the switch (3 s). */
const COMP_REPLY_MS = 10_000;
async function answerCompAsk(ask: number, choice: CompChoice) {
  const id = fire({ cmd: "comp_answer", ask, choice }, "compAnswer");
  return id ? await awaitReply(id, COMP_REPLY_MS) : { ok: false, error: "Not sent — try again" };
}

// The overrides (speeds plan v5 S2): a row shows `pending ?? status` — a
// value handed over stays shown until its echo or 1 s (overrideRate.ts);
// each `commit` is the ONE writer of its command. The writer checks the row's
// admission once more (Codex R728 MT-I184: the slider ends an interaction a
// gate loss interrupted — this is the belt, never the fix); an adopted status
// with its receipt is the one edge that confirms a value (MT-I186).
const adoptedReceipt = (fn: (rx: number | undefined) => void) => onStatusAdopted(stIn => fn(statusReceiptOf(stIn)));
const overrideOpen = (rowOpen: boolean) => !!permissions.value.override && rowOpen;
const { shown: feedShown, pending: feedPending, commit: commitFeed } =
  useOverrideRate(feedOverrideValue, connected,
    scale => (overrideOpen(feedOvrEnabled.value) ? send({ cmd: "set_feed_override", scale }) : null), adoptedReceipt);
const { shown: spindleShown, pending: spindlePending, commit: commitSpindle } =
  useOverrideRate(spindleOverrideValue, connected,
    scale => (overrideOpen(spindleOvrEnabled.value) ? send({ cmd: "set_spindle_override", scale }) : null), adoptedReceipt);
const { shown: rapidShown, pending: rapidPending, commit: commitRapid } =
  useOverrideRate(rapidOverrideValue, connected,
    scale => (overrideOpen(rapidOvrAvailable.value) ? send({ cmd: "set_rapid_override", scale }) : null), adoptedReceipt);

function setOverride(which: "feed" | "spindle" | "rapid", percent: number) {
  if (which === "feed") commitFeed(percent);
  else if (which === "spindle") commitSpindle(percent);
  else commitRapid(percent);
}

// Machine native unit (from INI [TRAJ]LINEAR_UNITS — static, not affected by G20/G21)
const linearUnit = computed(() => ini.value.linear_units ?? "mm");
const lcncRun = computed(() => viewerInit.value?.lcnc_run ?? null);

// Max jog velocity from INI [DISPLAY]MAX_LINEAR_VELOCITY (u/s)
const maxJogVel = computed(() => {
  const v = ini.value.max_jog_velocity ?? ini.value.max_velocity;
  return (v != null && Number.isFinite(v) && v > 0) ? v : 50;
});

// INI config: jog
const defaultJogVel = computed(() => {
  const v = ini.value.default_jog_velocity;
  return (v != null && Number.isFinite(v) && v > 0) ? v : 10;
});
const minJogVel = computed(() => {
  const v = ini.value.min_jog_velocity;
  return (v != null && Number.isFinite(v) && v > 0) ? v : 0.1;
});
// Angular (rotary) jog velocity from INI [DISPLAY]
const defaultAngularJogVel = computed(() => {
  const v = ini.value.default_angular_jog_velocity;
  return (v != null && Number.isFinite(v) && v > 0) ? v : 10;
});
const maxAngularJogVel = computed(() => {
  const v = ini.value.max_angular_jog_velocity;
  return (v != null && Number.isFinite(v) && v > 0) ? v : 50;
});
const minAngularJogVel = computed(() => {
  const v = ini.value.min_angular_jog_velocity;
  return (v != null && Number.isFinite(v) && v > 0) ? v : 0.1;
});

const iniIncrements = computed<number[] | null>(() => {
  const v = ini.value.increments;
  return Array.isArray(v) && v.length > 0 ? v : null;
});

// INI config: spindle
const defaultSpindleSpeed = computed(() => {
  const v = ini.value.default_spindle_speed;
  return (v != null && Number.isFinite(v) && v > 0) ? v : 1000;
});
// The jog speeds, the jog step and the RPM: a reload of the page keeps them, a
// restart of LinuxCNC brings back these start values (preselections.ts).
const preselect = usePreselections({
  before: { jogVel: 10, angularJogVel: 10, jogIncrement: 0, rpm: 1000 },
  starts: computed(() => viewerInit.value && {
    jogVel: defaultJogVel.value, angularJogVel: defaultAngularJogVel.value, jogIncrement: 0, rpm: defaultSpindleSpeed.value,
  }),
  run: lcncRun,
  connected,
  unit: linearUnit,
  lengths: ["jogVel", "jogIncrement"],
});
const minSpindleSpeed = computed(() => {
  const v = ini.value.min_spindle_speed;
  return (v != null && Number.isFinite(v) && v >= 0) ? v : 0;
});
const maxSpindleSpeed = computed(() => {
  const v = ini.value.max_spindle_speed;
  return (v != null && Number.isFinite(v) && v > 0) ? v : 99999;
});
// [SPINDLE_n] INCREMENT — RPM step for +/- buttons. Used by motion controller
// when spinning (SPINDLE_INCREASE/DECREASE); applied client-side when staging.
const spindleIncrement = computed(() => {
  const v = ini.value.spindle_increment;
  return (v != null && Number.isFinite(v) && v > 0) ? v : 100;
});

// INI config: overrides (INI 0-1 fractions → percentage integers)
const minSpindleOverride = computed(() => {
  const v = ini.value.min_spindle_override;
  return (v != null && Number.isFinite(v)) ? Math.round(v * 100) : 50;
});
const maxSpindleOverride = computed(() => {
  const v = ini.value.max_spindle_override;
  return (v != null && Number.isFinite(v)) ? Math.round(v * 100) : 200;
});
const maxFeedOverride = computed(() => {
  const v = ini.value.max_feed_override;
  return (v != null && Number.isFinite(v)) ? Math.round(v * 100) : 200;
});

// Spindle state
const spindleSpeed = computed(() => st.value.spindle_speed ?? null);
const spindleActual = computed(() => st.value.spindle_speed_actual ?? null);
const spindleDirection = computed(() => st.value.spindle_direction ?? null);

// Spindle popover state
const rpmInput = preselect.values.rpm;
const isForward = computed(() => spindleDirection.value === SPINDLE_FORWARD);
const isReverse = computed(() => spindleDirection.value === SPINDLE_REVERSE);
const isSpinning = computed(() => isForward.value || isReverse.value);

// Coolant state
const floodOn = computed(() => !!st.value.flood);
const mistOn = computed(() => !!st.value.mist);
function toggleFlood() {
  fire({ cmd: floodOn.value ? "flood_off" : "flood_on" }, ACTION_GATES.coolant);
}
function toggleMist() {
  fire({ cmd: mistOn.value ? "mist_off" : "mist_on" }, ACTION_GATES.coolant);
}

// Program switches
const optionalStopOn = computed(() => !!st.value.optional_stop);
const blockDeleteOn = computed(() => !!st.value.block_delete);

// Server-authoritative toggles (state comes from st.value). These used to route
// around fire() because its flat 200 ms cooldown made a flag toggle feel laggy
// and dropped a deliberate second click; with per-command transport policy
// (lcnc.ts COMMAND_COOLDOWN_MS) they hold no latch and can use the one path.
function toggleOptionalStop() {
  fire({ cmd: "set_optional_stop", value: !optionalStopOn.value }, "override");
}
function toggleBlockDelete() {
  fire({ cmd: "set_block_delete", value: !blockDeleteOn.value }, "override");
}

// Dialog state — see useDialogState.ts. Holds settings, gcode-reference,
// messages, shutdown-confirm, stats, and compensation-toggle dialogs.
const {
  settingsDialogOpen,
  gcodeRefOpen,
  gcodeRefAt,
  gcodeRefActive,
  messagesDialogOpen,
  openDialog,
  openMessages,
  closeMessages,
  closeSettings,
  openGcodeRef,
  showShutdownConfirm,
  statsDialogOpen,
  compConfirmPending,
  compMap,
  requestCompToggle,
  confirmCompToggle,
  cancelCompToggle,
} = useDialogState({ markMessagesRead, fire, surfaceMap: () => surfaceMap.value, guardSettingsClose: p => guardSettingsClose(p) });

// The banner's messages button: all the center holds; what is unread is said too.
const messagesLetter = computed(() => unreadCount.value > 0 ? Mail : MailOpen);
const messagesWord = computed(() => messages.value.length === 0 ? "Messages" : messages.value.length === 1 ? "message" : "messages");
const messagesLabel = computed(() => messages.value.length === 0 ? "Messages"
  : `${messages.value.length} ${messagesWord.value}${unreadCount.value > 0 ? `, ${unreadCount.value} unread` : ""}`);

// Settings closes over a draft only after an explicit Discard (UI-K16): the
// gamepad wizard and the G30 position are local to the panel and were lost by
// every close path. Settings themselves save automatically — no ask. A G30
// save on its way closes nothing: its outcome is shown in there (at most 15 s;
// said at the pressed button, else at the dialog's X).
const settingsPanelRef = ref<{ unsavedDraft: () => string | null; closeBlock: () => string | null; discardDraft: () => void } | null>(null);
const settingsDiscard = ref<{ what: string; proceed: () => void } | null>(null);
function guardSettingsClose(proceed: () => void): boolean {
  const block = settingsPanelRef.value?.closeBlock() ?? null;
  if (block) {
    const pressed = window.event?.target;
    showBtnHint((pressed instanceof Element ? pressed.closest("button") : null)
      ?? document.querySelector('[role="dialog"] [aria-label="Close settings"]'), block);
    return true;
  }
  const what = settingsPanelRef.value?.unsavedDraft() ?? null;
  if (!what) return false;
  settingsDiscard.value = { what, proceed };
  return true;
}
function confirmSettingsDiscard() {
  const pending = settingsDiscard.value;
  settingsDiscard.value = null;
  if (!pending) return;
  settingsPanelRef.value?.discardDraft();
  pending.proceed();
}

// Macro state + execution (macro FILES, package 5). See useMacros.ts.
const {
  macroBarNames,
  macroBarDraft,
  setMacroBar,
  macroParamDialog,
  dialogFile,
  dialogFileBlock,
  runMacroFile,
  confirmMacroParams,
  macroExecuteKey,
} = useMacros({ fire });
// The bar's items: the macro files in `bar` — one derivation for the bar in
// either orientation.
const macroBar = computed(() => macroBarItems(macroBarNames.value, macroFolder.value));
function runBarItem(item: MacroBarItem) {
  runMacroFile(item.file);
}

const toolTableRef = ref<InstanceType<typeof ToolTablePanel> | null>(null);
// The toolsetter as the SERVER confirmed it (Codex R15 B1): its values go to
// the machine only once it is set up — TOOLSETTER_FALLBACK is a form's
// starting point, and a config without a saved section used to push its
// zeros on every Measure Current.
const toolsetter = computed(() => confirmedToolsetter());
const toolsetterReason = computed(() => (toolsetter.value.ok ? undefined : toolsetter.value.reason));
const unloadUsesToolsetter = computed(() => {
  void settingsVersion.value;
  return loadMachineDefaults().toolChangeMode === "m600";
});

/**
 * A routine the WebUI starts as ONE job the gateway validates and builds
 * (settings split package 3, R336 — `probe_run`, `surface_scan_run`,
 * `tool_measure`, `tool_unload_measure`): its values, of its purpose only,
 * go into the interpreter first (the var file is read only at LinuxCNC's
 * start) and the line goes only once they are taken over; an abort from any
 * client cancels that handler, and its switch is checked at every write.
 * Codex R16 XZ-06: the browser used to hold the continuation between two
 * commands — Abort never reached it, and a delayed reply started the
 * measurement after the abort. Nothing is sent after the reply; it only
 * says what happened. Returns whether the gateway started the line.
 */
async function fireJob(label: string, job: Extract<WsCommand, { cmd: "probe_run" | "surface_scan_run" | "tool_measure" | "tool_unload_measure" }>,
                       gate: keyof Permissions): Promise<boolean> {
  if (busy.value) { console.warn(`[fireJob] ${label} dropped: another command is settling`); return false; }
  if (!permissions.value[gate]) {
    pushMessage(OPERATOR_ERROR, `${label} not sent — ${permissionReasons.value[gate] ?? "not available"}`);
    return false;
  }
  busy.value = true;
  try {
    // The values' MDI waits up to 5 s per chunk in the gateway.
    const reply = await request(job, 15000);
    if (!reply) {
      // Sent, unanswered: the gateway may still start it — never "not sent".
      pushMessage(OPERATOR_ERROR, `${label}: no reply from the gateway — watch the machine`);
      return false;
    }
    if (reply.ok === false) {
      pushMessage(OPERATOR_ERROR, `${label} not started — ${reply.error ?? "refused"}`);
      return false;
    }
    return true;
  } finally {
    window.setTimeout(() => (busy.value = false), cooldownFor(job.cmd));
  }
}

/** Every M600 the WebUI starts (Measure Current, Unload and a table load in
 *  M600 mode): only with the toolsetter set up — the gateway applies the
 *  values IT holds (the confirmed section), never this page's. `tool` 0 =
 *  unload. */
async function toolsetterJob(label: string, tool: number): Promise<boolean> {
  const setup = toolsetter.value;
  if (!setup.ok) { pushMessage(OPERATOR_ERROR, `${label} not sent — ${setup.reason}`); return false; }
  // `T0 M600` measures nothing: an unload asks no rotary at 0
  return tool > 0 ? fireJob(label, { cmd: "tool_measure", tool }, "toolMeasure")
    : fireJob(label, { cmd: "tool_unload_measure" }, "machineFrame");
}
provide(TOOLSETTER_JOB_KEY, toolsetterJob);

function measureAuto() {
  const t = st.value.tool_number;
  if (!t) { pushMessage(OPERATOR_ERROR, "Measure Current — no tool loaded"); return; }
  if (!permissions.value.toolMeasure || st.value.probing) {
    pushMessage(OPERATOR_ERROR, `Measure Current not sent — ${permissionReasons.value.toolMeasure ?? (st.value.probing ? "a probe is running" : "not available")}`);
    return;
  }
  void toolsetterJob("Measure Current", t);
}

function unloadTool() {
  if (!permissions.value.machineFrame) {
    pushMessage(OPERATOR_ERROR, `Unload not sent — ${permissionReasons.value.machineFrame ?? "not available"}`);
    return;
  }
  if (unloadUsesToolsetter.value) {
    void toolsetterJob("Unload", 0);
  } else {
    // The standard tool change needs no toolsetter.
    fire({ cmd: "tool_change", tool_number: 0 }, 'machineFrame');
  }
}

// Probe status (used in tool table dialog action bar)
const probeStatus = computed(() => {
  if (st.value.probing) return "PROBING";
  if (st.value.probe_tripped) return "TRIPPED";
  return "IDLE";
});
const probeStatusClass = computed(() => {
  if (st.value.probing) return "probing";
  if (st.value.probe_tripped) return "tripped";
  return "";
});
const probeIndicatorClass = computed(() => {
  if (st.value.probe_input === true) return "tripped";
  return "";
});

// Message popover helpers

// navigator.clipboard is only exposed in secure contexts (HTTPS or
// localhost). The gateway binds 0.0.0.0 by design so the UI is reached
// over LAN HTTP from another machine — a non-secure context. The
// execCommand path is the LAN-HTTP fallback, not legacy cruft. Do NOT
// strip without an HTTPS plan; the failure mode is a runtime TypeError
// on every copy click. See commits e4fdd63 (removal) and the follow-up.
function copyToClipboard(text: string): void {
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).catch(err => {
      if (!fallbackCopy(text)) console.error("clipboard copy failed:", err);
    });
    return;
  }
  if (!fallbackCopy(text)) {
    console.error("clipboard copy failed: no API available");
  }
}

function fallbackCopy(text: string): boolean {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try {
    return document.execCommand("copy");
  } catch {
    return false;  // a clipboard fallback must not throw to the caller
  } finally {
    document.body.removeChild(ta);
  }
}



/** ---------- actions ---------- */
function arm(v: boolean) {
  send({ cmd: "arm", armed: v });
  // armed.value updates when the gateway reply arrives (server-authoritative)
}

/** ---------- idle auto-disarm ----------
 * Armed is pure command authorization (it never aborts motion — see the
 * armed-is-authorization rule), so expiring it on an untouched client
 * restores the accidental-tap protection when the operator walks away.
 * Refuses to fire unless the interp is IDLE, nothing is probing, and no
 * jog is held: while a program runs/pauses or a jog is live, Abort and
 * jog_stop must stay one tap away without a re-arm.
 * Activity = pointer/key input OR any command round-trip (lastReply),
 * so gamepad-only operation counts as activity too. */
let lastActivityTs = Date.now();
function noteActivity() { lastActivityTs = Date.now(); }
watch(lastReply, noteActivity);
let autoDisarmTimer = 0;
function checkAutoDisarm() {
  const min = loadMachineDefaults().autoDisarmMin;
  if (!min || !armed.value) return;
  if (interpState.value !== INTERP_IDLE || st.value.probing) return;
  if (activeJogKeys.size > 0) return;
  if (Date.now() - lastActivityTs < min * 60_000) return;
  arm(false);
  pushMessage(OPERATOR_DISPLAY, `Auto-disarmed after ${min} min of inactivity (Settings → Machine → Idle Auto-Disarm).`);
}
onMounted(() => {
  document.addEventListener("pointerdown", noteActivity, { capture: true, passive: true });
  document.addEventListener("keydown", noteActivity, { capture: true, passive: true });
  autoDisarmTimer = window.setInterval(checkAutoDisarm, 30_000);
});
onUnmounted(() => {
  document.removeEventListener("pointerdown", noteActivity, true);
  document.removeEventListener("keydown", noteActivity, true);
  clearInterval(autoDisarmTimer);
});

/** ---------- scroll-edge affordances (strip + macro bar) ----------
 * Toggles .strip-more (content beyond the far edge) and .strip-scrolled
 * (content hidden at the near edge) on each scroller, fading the
 * .stripFade/.stripFadeStart gradients (strip's near edge is the pinned
 * SafetyStrip's ::after instead). Children are observed too because
 * scrollWidth grows when content arrives (axis chunks after viewer_init)
 * without the scroller itself resizing. The macro bar is v-if-mounted,
 * so attachment re-runs when the macro list changes. */
const fadeEls = new Set<HTMLElement>();
let fadeRo: ResizeObserver | null = null;
function updateScrollFades() {
  for (const el of fadeEls) {
    if (!el.isConnected) { fadeEls.delete(el); continue; }
    const more =
      el.scrollLeft + el.clientWidth < el.scrollWidth - 1 ||
      el.scrollTop + el.clientHeight < el.scrollHeight - 1;
    el.classList.toggle("strip-more", more);
    el.classList.toggle("strip-scrolled", el.scrollLeft > 1 || el.scrollTop > 1);
  }
}
function attachScrollFades() {
  fadeRo ??= new ResizeObserver(updateScrollFades);
  for (const el of document.querySelectorAll<HTMLElement>(".strip, .macroScroll")) {
    if (fadeEls.has(el)) continue;
    fadeEls.add(el);
    el.addEventListener("scroll", updateScrollFades, { passive: true });
    fadeRo.observe(el);
    for (const c of el.children) fadeRo.observe(c);
  }
  updateScrollFades();
}
onMounted(attachScrollFades);
watch(() => macroBar.value.items.length, () => nextTick(attachScrollFades));
// The macro bar changes its place with the orientation (a new element): its
// fades attach again, a focused macro keeps its focus on the same macro, and
// an open parameter dialog returns to the new button (package 5, stage A —
// matched by the macro's id, never by position).
/** The macro a bar control belongs to: the button carries data-macro-id, a
 *  dimmed one's .btnTip wrapper holds it (detached elements work too). */
function macroIdOf(el: Element | null | undefined): string | undefined {
  if (!el?.closest(".macroBar")) return undefined;
  return (el.closest<HTMLElement>("[data-macro-id]") ?? el.querySelector<HTMLElement>("[data-macro-id]"))?.dataset.macroId;
}
function macroControl(id: string | undefined): HTMLElement | null {
  const b = id ? document.querySelector<HTMLElement>(`.macroBar [data-macro-id="${CSS.escape(id)}"]`) : null;
  return b?.closest<HTMLElement>(".btnTip") ?? b;
}
watch(isPortrait, () => {
  const focusedId = macroIdOf(document.activeElement);
  nextTick(() => {
    attachScrollFades();
    repointOpeners(old => macroControl(macroIdOf(old)));
    if (focusedId) macroControl(focusedId)?.focus();
  });
}, { flush: "pre" });
// Strip content swaps (keypad in/out) change scrollWidth without resizing
// the strip itself — re-check the edge fades.
watch(stripLayout, () => nextTick(attachScrollFades));
onUnmounted(() => {
  fadeRo?.disconnect();
  fadeRo = null;
  fadeEls.clear();
});

/** ---------- local UI jog ---------- */
// jogVel in machine units/s, angularJogVel in deg/s for the rotary axes;
// jogIncrement: 0 = continuous, > 0 = distance in machine units
const { jogVel, angularJogVel, jogIncrement } = preselect.values;
// A jog runs at the speed the row SHOWS: while its slider is held that is the
// draft, for the screen, the keys and the gamepad alike (Codex R878 MT-I395).
const jogDraft = reactive<{ linear: number | null; rotary: number | null }>({ linear: null, rotary: null });
const shownJogVel = computed(() => jogDraft.linear ?? jogVel.value);
const shownAngularJogVel = computed(() => jogDraft.rotary ?? angularJogVel.value);

// Axis list from viewer_init (gateway derives from axis_mask). Empty until
// viewer_init arrives — axis-dependent UI is gated behind `armed` anyway.
const axes = computed<string[]>(() => viewerInit.value?.axes ?? []);

// Machine STL parts list (for dynamic color pickers in Settings)
const machineParts = computed<Array<{ id: string; group: string | null; direction: string | null; color: [number, number, number] | null }>>(() => {
  const vi = viewerInit.value;
  if (!vi?.parts) return [];
  // Build group → direction map from kinematics. Axis colors mark LINEAR
  // axes (matches ThreeViewer's material mapping) — rotary groups excluded.
  const groupDir: Record<string, string> = {};
  const kin = vi.kinematics;
  if (Array.isArray(kin)) {
    for (const k of kin) if (k.direction && k.type !== "rotate") groupDir[k.group] = k.direction;
  } else if (kin && typeof kin === "object") {
    for (const key of Object.keys(kin)) groupDir[key] = key;
  }
  return vi.parts.map(p => {
    const grp = p.group ?? p.parent ?? null;
    return {
      id: p.id,
      group: grp,
      direction: grp ? (groupDir[grp] ?? null) : null,
      color: (p.color as [number, number, number] | undefined) ?? null,
    };
  });
});

function setMachinePartColor(partId: string, color: string | null) {
  viewerRef.value?.setMachinePartColor?.(partId, color);
}

function setMachineEdges(on: boolean) {
  viewerRef.value?.setMachineEdges?.(on);
}

// Settings changed a viewer colour or the palette mode (design wave D8c).
function applyPaletteFromSettings() {
  viewerRef.value?.applyPaletteFromSettings?.();
}

provide("machineParts", machineParts);
provide("setMachinePartColor", setMachinePartColor);
provide("setMachineEdges", setMachineEdges);
provide("applyPaletteFromSettings", applyPaletteFromSettings);

function setProjection(proj: "perspective" | "parallel") {
  const wantOrtho = proj === "parallel";
  const v = viewerRef.value;
  // defineExpose unwraps refs: v.isOrtho is a plain boolean on the exposed
  // instance (a `.value` read here was undefined → every call blind-toggled).
  if (v && v.isOrtho !== wantOrtho) v.switchProjection?.();
}

const runFromLineEnabled = ref(loadMachineDefaults().runFromLine);

const touchoff = ref<number[]>([0, 0, 0]);

// Resize touchoff when axes change (e.g. 3→5 axes on reconnect)
watch(axes, (a) => {
  if (touchoff.value.length !== a.length) {
    const copy = [...touchoff.value];
    copy.length = a.length;
    for (let i = 0; i < a.length; i++) if (copy[i] == null) copy[i] = 0;
    touchoff.value = copy;
  }
});

function setJogVel(v: number) { preselect.choose("jogVel", v); }
function setAngularJogVel(v: number) { preselect.choose("angularJogVel", v); }

// rpmInput is the PRESELECTION for the next Fwd / Rev (button gates BG-05),
// free in every state; while the spindle turns it follows the commanded speed
// — its MAGNITUDE (reverse is negative in LinuxCNC, F4) — unless the operator
// holds a value the controller has not taken (BG-27). rpmPreselect.ts.
const { commandedRpm, set: setRpmPreselect } = useRpmPreselect({
  speed: spindleSpeed, spinning: isSpinning, fresh: statusFresh,
  choose: (v, pending) => preselect.choose("rpm", v, pending), turnsAt: v => preselect.turnsAt("rpm", v),
});

/**
 * The single client path for a state-changing command (issue #31).
 *
 * Adds two things over raw send(): an imperative permission re-check
 * (defense-in-depth behind Gate.vue's fieldset, in case DOM state drifted) and
 * the anti-spam busy latch. The gate is READ from the backend-broadcast
 * permissions — never re-derived here.
 *
 * The latch NEVER applies to a stop command (isNeverDebounced): `abort` was
 * routed through here from the keyboard and gamepad and could be silently
 * discarded within another action's cooldown. Its permission gate still
 * applies; only the debounce is bypassed. Cooldown length is per-command
 * transport policy (cooldownFor), which is why a flag toggle no longer needs
 * to route around fire() to feel responsive.
 *
 * A drop is logged, not silent — the same honesty rule the backend follows.
 */
function fire(payload: WsCommand, gate?: keyof Permissions, cooldownMs?: number): string | null {
  const cmd = String(payload?.cmd ?? "");
  const neverDebounced = isNeverDebounced(cmd);
  if (busy.value && !neverDebounced) {
    console.warn(`[fire] ${cmd} dropped: another command is settling`);
    return null;
  }
  if (gate && !permissions.value[gate]) {
    // Loud in the message center too (U-06): a control that looked live and
    // did nothing is the same silence as an unexplained dimmed one.
    const why = permissionReasons.value[gate] ?? `gate '${gate}' is closed`;
    console.warn(`[fire] ${cmd} dropped: gate '${gate}' is closed`);
    pushMessage(OPERATOR_ERROR, `${cmd} not sent — ${why}`);
    return null;
  }
  const hold = cooldownMs ?? cooldownFor(cmd);
  if (hold <= 0) return send(payload);   // no latch: nothing to release
  busy.value = true;
  try {
    return send(payload);
  } finally {
    window.setTimeout(() => (busy.value = false), hold);
  }
}

function onRunProbe({ vars, macro }: { vars: Record<string, number>; macro: string }) {
  // a calibration cycle needs every rotary at 0, a probing cycle the head upright
  void fireJob("Probe", { cmd: "probe_run", routine: macro, vars }, macro.startsWith("probe_cal_") ? "toolMeasure" : "probeCycle");
}
function onRunSurface(vars: Record<string, number>) {
  void fireJob("Surface scan", { cmd: "surface_scan_run", vars }, "surfaceScan");
}

// Reachable by descendants that cannot see this closure, so a component never
// has to fall back to raw send() for a state-changing command (issue #31).
provide(FIRE_KEY, fire);

// Touch-off math + Z-eoffset compensation. See useTouchoffMath.ts.
const { setAxis, setAll, setG5x } = useTouchoffMath({ axes, fire });

// Homing is ZERO-tier on the backend (idle + !eoffset), not idle.
function homeAll() {
  fire({ cmd: "home_all" }, ACTION_GATES.homeAll);
}

function unhomeAll() {
  fire({ cmd: "unhome_all" }, 'zero');
}

// Joint letters outside their own soft-limit window (status
// joints_beyond_limit): motion refuses every world-mode move meanwhile, the
// gateway jogs in joint mode until they are back inside — the banner says so.
const jointsBeyondLimit = computed<string[]>(() => {
  const j = st.value.joints_beyond_limit;
  return Array.isArray(j) ? j.map(String) : [];
});

const homedJoints = computed<boolean[]>(() => {
  const hj = st.value.homed_joints;
  return Array.isArray(hj) ? hj.map(Boolean) : [];
});

// Per AXIS (package 3a F-HOME.S2b): the gateway names the joint from the
// declared mapping and refuses an unclear one or a home group.
function homeAxis(axis: number) {
  fire({ cmd: "home", axis }, 'zero');
}

function unhomeAxis(axis: number) {
  fire({ cmd: "unhome", axis }, 'zero');
}
const homeAxes = computed(() => Array.isArray(st.value.home_axes) ? st.value.home_axes : null);



// ---- The start question (start message, plans v2 + v3, Codex R502–R504) ----
// ONE attempt at a time, owned from its send (startAttempt.ts): the button,
// Space and the gamepad start through `requestStart`; the gateway answers
// ok, an error or `ask`. The question's dialog shows what is not finished
// and the ONE action startCheck.ts picks; it opens held through the press
// that caused it (heldThroughPress — the hold fires with the finger down).
const START_GATE: Record<StartAction, keyof Permissions> = { start: ACTION_GATES.start, step: "step", rfl: "run" };
const startAttempts = createStartAttempts({
  // the attempt's sends: the gate re-checked, no busy latch (the attempt
  // itself sends nothing twice; its consent may follow its ask within ms)
  send(cmd) {
    const gate = START_GATE[(startAttempts.current.value?.action ?? "start") as StartAction];
    if (!permissions.value[gate]) {
      pushMessage(OPERATOR_ERROR, `${String(cmd.cmd)} not sent — ${permissionReasons.value[gate] ?? "not available"}`);
      return null;
    }
    return send(cmd as unknown as WsCommand);
  },
  awaitReply: (id, ms) => awaitReply(id, ms),
  connKey: () => connKey(),
  activeProgramId: () => activeProgramId.value,
  claim: () => claimOf(startPage.value),
  report: reportStart,
  // the run record SENT now — the run known at a send (Codex R524)
  knownRunId: () => (runBasis.value?.state === "sent" ? runBasis.value.runId : null),
});
const startAttempt = startAttempts.current;
/** The page's own check, live (startCheck.pageCheck). */
const startPage = computed(() => {
  const g = viewerGcode.value, o = previewOrigin.value, pr = previewRefresh.value;
  const sweep = simView.sweep;
  return pageCheck({
    simulationOn: simulationOn.value,
    activeId: activeProgramId.value,
    shownProgramId: g?.programId ?? null, shownVersion: g?.publishedVersion ?? null,
    originProgramId: o?.programId ?? null, originVersion: o?.version ?? null,
    previewWords: previewWaitView.value.hud,
    refresh: pr && pr.programId === activeProgramId.value
      ? { first: !!pr.first, label: previewRefreshLabel(pr.reason), pct: previewRefreshPct.value } : null,
    failed: shownPreviewInvalid.value
      ? (previewFailed.value?.programId === activeProgramId.value ? previewFailed.value.detail : "the last parse attempt failed")
      : null,
    decoding: previewDecoding.value, basisPending: previewBasisPending.value,
    sweep,
  });
});
function reportStart(a: Attempt): void {
  const what = a.action === "rfl" ? "Run from line" : a.action === "step" ? "Step" : "Start";
  if (a.state === "refused" && a.error && a.error !== "not sent") pushMessage(OPERATOR_ERROR, `${what} not started — ${a.error}`);
  else if (a.state === "no_reply") pushMessage(OPERATOR_ERROR, "Start sent — no reply; see the machine state");
  else if (a.state === "superseded" && a.error === VOIDED_WORDS) pushMessage(OPERATOR_DISPLAY, VOIDED_WORDS, "status");
}
/** A start from idle, whatever gesture. The base is the command as it will
 *  go out on every send of this attempt (Run from line: the frozen job). */
function requestStart(action: StartAction, base: Record<string, unknown>): void {
  const r = startAttempts.request(action, base);
  if (r !== "sent") console.warn(`[start] ${action} not sent: ${r === "pending" ? "a start is on its way" : "the question is open"}`);
}
// The question, held through the press that caused it: it opens once every
// press has had its click, it closes once every press has ended (R502
// MT502-04 — the hold fires with the finger still down).
const startAskShown = heldThroughPress(() => (startAttempt.value?.state === "asking" ? startAttempt.value : null), v => v === null);
const startAskView = computed(() => {
  const a = startAskShown.value;
  if (!a || !a.ask) return null;
  const view = startAction(a.ask, startPage.value, a.ask.ask_restricted === true, a.action, a.ask.start_line);
  const now = a.action === "step" ? "Step now" : a.action === "rfl" ? `Run from Line ${a.ask.start_line}` : "Start now";
  const plain = a.action === "step" ? "Step" : a.action === "rfl" ? now : "Start";
  const type = a.action === "step" ? (view.consent ? "stepAsk" : "step")
    : view.consent || view.variant === "warn" ? "startAsk" : "start";
  return { title: startTitle(view, a.action, a.ask.start_line), lines: startLines(a.ask, startPage.value),
           consequence: view.consequence, label: view.label, labels: [...new Set([now, plain])],
           type: type as "start" | "startAsk" | "step" | "stepAsk", consent: view.consent,
           holdKey: startHoldKey(a.id, a.ask, view) };
});
function confirmStartAsk(): void {
  const v = startAskView.value;
  if (v) startAttempts.confirm(v.consent);
}
// the ground of an open question changed: it closes (a sent start's own
// reply decides — startAttempt.ts)
watch(activeProgramId, () => startAttempts.supersede("program changed"));
watch(connected, (c) => { if (!c) startAttempts.connectionLost(); });
// a busy interpreter — MDI included — closes an OPEN question only: a sent
// start's own preparation writes MDI before its record and AUTO write, and
// their question stays its own (Codex R522 MT-I64)
watch(() => status.value?.data?.interp_state, (st) => {
  if (st != null && st !== INTERP_IDLE) startAttempts.machineBusy("a run began");
});
// a PROGRAM run began — a run record that turned SENT, by its identity, even
// when the frame already shows the interpreter idle again (a short foreign run,
// `sending` → `sent` both at idle — Codex R524; `sending` alone and `unsent`
// prove no run): the ground of a sent start's later question moved (R517
// MT-I55; its own ok / accepted still decides; the run known at the send is no
// new event — startAttempt.runSent). Never the start's own MDI (MT-I64).
const programRunId = computed(() => (runBasis.value?.state === "sent" ? runBasis.value.runId : null));
watch(programRunId, (id) => { if (id != null) startAttempts.runSent(id); });
watch(rflStatus, (st) => { if (st) startAttempts.onRflStatus(st); });
// an Abort or E-Stop voided the gateway's open ask (Codex R505 S3)
watch(startAskVoided, (v) => { if (v) startAttempts.onVoided(v.askId, v.attempt); });

function cycleStart() {
  requestStart("start", { cmd: "cycle_start" });
}

function runFromLine(opts: import("./gcodeRfl").RflRunOptions) {
  // ONE command, sent at the confirmation (Codex R16 XZ-07): the program it
  // was confirmed on rides along (the gateway refuses another), and so do
  // the toolsetter's values for the pre-measurement — the gateway sets them
  // before its M600. An await between the two let another program arrive
  // and run with this one's line, tool and entry position.
  let probeVars: Record<string, number> | undefined;
  if (opts.preTool > 0) {
    const setup = toolsetter.value;
    if (!setup.ok) { pushMessage(OPERATOR_ERROR, `Run from line not started — ${setup.reason}`); return; }
    probeVars = toolsetterVarMap(setup.values);
  }
  // ONE frozen job (start message v3 §D.1): every send of this attempt —
  // the first, and the consent its ask at the entry may draw — carries it
  // unchanged; nothing is read again from the dialog
  requestStart("rfl", {
    cmd: "auto_run",
    line: opts.line,
    file: opts.program.file,
    version: opts.program.version,
    source: opts.program.source,
    program_id: opts.program.programId,
    spindle_dir: opts.spindleDir !== "off" ? opts.spindleDir : undefined,
    spindle_speed: opts.spindleDir !== "off" ? opts.spindleSpeed : undefined,
    // RFL × M600 guard: measure this tool via MDI first (gateway bg sequence),
    // retract to G53 Z0 (never lowered — skipped when already at/above it),
    // and rapid to the derived start XY before AUTO_RUN.
    pre_tool: opts.preTool > 0 ? opts.preTool : undefined,
    probe_vars: probeVars,
    safe_z: opts.safeZ || undefined,
    entry_x: opts.entry?.x ?? undefined,
    entry_y: opts.entry?.y ?? undefined,
    entry_wcs: opts.entry?.wcs ?? undefined,
    entry_units: opts.entry?.units ?? undefined,
  });
}

function cycleStep() {
  // a step in a paused run continues it (no new record, no question); a
  // step from idle starts the program — the start question (Codex R502 Q-C6)
  if (status.value?.data?.paused) fire({ cmd: "auto_step" }, 'step');
  else requestStart("step", { cmd: "auto_step" });
}

function cyclePause() {
  fire({ cmd: "cycle_pause" }, 'pause');
}

function cycleResume() {
  fire({ cmd: "cycle_resume" }, 'resume');
}

function spindleForward(speed: number) {
  fire({ cmd: "spindle_forward", speed }, 'spindleManual');
}

function spindleReverse(speed: number) {
  fire({ cmd: "spindle_reverse", speed }, 'spindleManual');
}

// The spindle stop at idle needs no arm and no homing (button gates BG-18).
function spindleStop() {
  fire({ cmd: "spindle_stop" }, 'spindleStop');
}

function spindleIncrease() {
  if (isSpinning.value) {
    fire({ cmd: "spindle_increase" }, 'spindleManual');
  } else {
    if (!permissions.value.spindleManual) return;
    setRpmPreselect(Math.min(maxSpindleSpeed.value, rpmInput.value + spindleIncrement.value));
  }
}

function spindleDecrease() {
  if (isSpinning.value) {
    fire({ cmd: "spindle_decrease" }, 'spindleManual');
  } else {
    if (!permissions.value.spindleManual) return;
    setRpmPreselect(Math.max(minSpindleSpeed.value, rpmInput.value - spindleIncrement.value));
  }
}

function loadFile(path: string) {
  fire({ cmd: "load_file", path }, 'programLoad');
}

/** The editor's own reload after a save (P2b-F1-2, R451): a request whose
 *  answer names its load's identity — null when refused or unanswered. What
 *  shows is still the observed status. */
async function reloadOwn(path: string): Promise<string | null> {
  // the fire() path (gate re-check + busy latch), with its reply
  if (busy.value || !permissions.value.programLoad) return null;
  const load: Extract<WsCommand, { cmd: "load_file" }> = { cmd: "load_file", path };
  busy.value = true;
  try {
    const r = await request(load);
    return r && r.ok !== false && typeof r.program_id === "string" ? r.program_id : null;
  } finally {
    window.setTimeout(() => (busy.value = false), cooldownFor(load.cmd));
  }
}

function unloadFile() {
  fire({ cmd: "unload_file" }, 'programLoad');
}

// Start's program context — the button, the shortcut and the gamepad read
// the same one (button gates BG-10, actionAdmission.ts): nobody editing,
// no load in flight (the displayed text not yet the published revision).
const startContext = computed<StartContext>(() => ({
  activeFile: activeFile.value,
  editing: gcodeEditActive.value,
  loading: gcodeRevision.value !== gcodeTextRevision.value,
  runLine: gcodeRunLine.value,
}));

/** ---------- keyboard shortcuts ---------- */
// See useKeyboardShortcuts.ts. Owns config, reverseKeyMap, jogActions,
// onKeyDown/onKeyUp, and the keydown/keyup window listeners. Cross-client
// sync (settingsVersion → re-read loadKeyboardDefaults) lives inside.
const {
  keyboardConfig,
  keyboardDraft,
  setKeyboardConfig,
  stopJogs: stopKeyboardJogs,
  jogActive: keyboardJogActive,
} = useKeyboardShortcuts({
  jogVel: shownJogVel,
  angularJogVel: shownAngularJogVel,
  jogIncrement,
  axes,
  permissions,
  canEstop: () => !pressResets(),
  startContext,
  jogAxisRefusal: axisJogRefusal,
  modalOpen,
  requestStart: () => requestStart("start", { cmd: "cycle_start" }),
  send,
  fire,
});

// Every dialog App renders is a DialogFrame, which registers itself in the
// modal registry and the dialog stack while it is mounted (design wave D2):
// while any is open — or the keypad — the shortcut map lets only E-Stop
// through.
/** The message center's Clear All asks first (N47). */
const clearMessagesAsk = ref(false);

/** ---------- gamepad jogging ---------- */
// The pad's configuration that ACTS is the server's (button gates BG-19);
// Settings edits the draft, which acts once the server holds it.
const gamepadConfig = ref<GamepadDefaults>(loadGamepadDefaults());
const gamepadDraft = ref<GamepadDefaults>(loadGamepadDraft());
const gamepadGated = computed(() => settingsDialogOpen.value);
// Every command the pad sends says so (`via`, settings split package 3): with
// the gamepad switched off the gateway refuses it — its stops excepted.
const gamepad = useGamepad({
  jogVel: shownJogVel,
  angularJogVel: shownAngularJogVel,
  jogIncrement,
  permissions,
  send: (cmd) => send(viaGamepad(cmd)),
  fire: (cmd, gate) => fire(viaGamepad(cmd), gate),
  startContext,
  requestStart: () => requestStart("start", viaGamepad({ cmd: "cycle_start" }) as unknown as Record<string, unknown>),
  jogAxisRefusal: axisJogRefusal,
  config: gamepadConfig,
  axes: computed(() => axes.value),
  gated: gamepadGated,
});

function setGamepadConfig(fields: Partial<GamepadDefaults>) {
  gamepadDraft.value = { ...gamepadDraft.value, ...fields };
  saveGamepadDefaults(fields);
}

watch(() => keyboardConfig.value.jogEnabled, (curr, prev) => {
  if (!curr && prev) stopAllJog();
});

watch(() => gamepadConfig.value.jogEnabled, (curr, prev) => {
  if (!curr && prev) gamepad.stopAllJog();
});

provide("gamepadAxes", gamepad.gamepadAxesState);
provide("gamepadButtons", gamepad.gamepadButtonsState);
provide("gamepadLogicalButtons", gamepad.gamepadLogicalButtons);
provide("gamepadLogicalSticks", gamepad.gamepadLogicalSticks);

// Re-read server-synced settings when another client saves.
// (the macro bar and keyboardConfig refresh via their own composable watchers.)
watch(settingsVersion, () => {
  const mach = loadMachineDefaults();
  runFromLineEnabled.value = mach.runFromLine;
  gamepadConfig.value = loadGamepadDefaults();
  gamepadDraft.value = loadGamepadDraft();
  const disp = loadDisplayDefaults();
  if (disp.theme !== themeMode.value) {
    themeMode.value = disp.theme;
    applyTheme(disp.theme);
  }
  if (disp.startFullscreen) armStartFullscreen();
  const vd = loadViewerDefaults();
  Object.assign(viewerLayers, vd.layers);
  viewerTrackMode.value = vd.trackingMode;
  viewerProjection.value = vd.projection;
});

/** ---------- safety: stop jog on focus loss ---------- */
// A started jog owns its stop (button gates BG-06): every gesture's own stop
// goes out — the pointer registry's, the keyboard's and the gamepad's, each
// from what the gesture STARTED. The per-axis sweep is the belt and braces;
// it no longer waits for the jog gate either — a closed start never closes
// the stop it needs (the gateway ignores a stop for an axis it did not start).
function stopAllJog() {
  const hadGesture = keyboardJogActive.value || activeJogKeys.size > 0;
  forceStopAllJogs();          // the pointer gestures' own stops
  stopKeyboardJogs();          // the keyboard gestures' own stops
  gamepad.stopAllJog();        // the pad's analog and D-pad gestures
  endAllLeases();              // any lease left (P1b): an explicit stop ends every gesture
  if (!hadGesture && !permissions.value.jog) return;
  if (isRunning.value || isPaused.value) return; // no jog during program execution
  for (let i = 0; i < axes.value.length; i++) {
    send({ cmd: "jog_stop", axis: i });
  }
}

/** The strip's E-Stop: the gateway ends this page's jog leases at its
 *  receipt (P1b); every source hears it here — a gesture still held is
 *  spent until its own release. */
function sendEstop() {
  send({ cmd: "estop" });
  endAllLeases({ wire: false });
}

// E-Stop Reset answers with its OUTCOME (P4-1, machine day 1.5, MT418-05):
// the gateway watches the controller after the write and replies confirmed,
// not confirmed ("E-Stop still active" — the chain stayed open) or unknown.
// Said AT the Reset button (the strip's E-Stop button in its reset form),
// once; no reply in time is "outcome unknown", never a success.
const ESTOP_RESET_REPLY_MS = 5_000;
const ESTOP_RESET_NO_REPLY = "No reply — outcome unknown";
const ESTOP_RESET_NOT_SENT = "Not sent — no connection";
const estopButton = () => document.querySelector('.strip [data-control="estop"]');
function sendEstopReset() {
  const id = send({ cmd: "estop_reset" });
  if (!id) { showBtnHint(estopButton, lastSendRefusal() ?? ESTOP_RESET_NOT_SENT); return; }
  void awaitReply(id, ESTOP_RESET_REPLY_MS).then((r) => {
    if (!r) showBtnHint(estopButton, ESTOP_RESET_NO_REPLY);
    else if (r.ok === false) showBtnHint(estopButton, typeof r.error === "string" ? r.error : "Reset refused");
  });
}

// Power off with an old status (status truth S3): the class `safety` is
// closed then — it would open Power on too — so the key takes its own way
// with the arm alone; the gateway checks the rest and answers.
function powerOff() {
  fire({ cmd: "machine_off" }, statusValidNow() ? "safety" : "armed");
}

function visHandler() {
  if (document.hidden) stopAllJog();
}

// useKeyboardShortcuts owns its own keydown/keyup window listeners.
onMounted(() => {
  initJogPointerSafety();
  window.addEventListener("blur", stopAllJog);
  document.addEventListener("visibilitychange", visHandler);
  if (features.value.gamepad) gamepad.start();
});
// The gamepad switched off: the pad is not read at all — what it started is
// stopped (stopAllJog in stop()); switched on, it acts once at rest.
watch(() => features.value.gamepad, on => { if (on) gamepad.start(); else gamepad.stop(); });

onUnmounted(() => {
  destroyJogPointerSafety();
  window.removeEventListener("blur", stopAllJog);
  document.removeEventListener("visibilitychange", visHandler);
  document.removeEventListener("focusin", onNumFocus);
  document.removeEventListener("fullscreenchange", onFullscreenChange);  // issue #32
  gamepad.stop();
});

/** ---------- Probe results from DEBUG EVAL messages ---------- */
const probeResults = ref<Record<string, number> | null>(null);

watch(status, (st) => {
  if (st?.probe_results && typeof st.probe_results === "object") {
    probeResults.value = st.probe_results;
  }
  // Surface map / comp grid are HTTP-fetched bulk channels carried across
  // every status frame (statusStore.noteBulkData). React on the VERSION EDGE,
  // not on presence: the values are now on every frame, so the old
  // presence-triggered `compGrid = null` would blank the grid mesh ~30×/s.
  //
  // Reacting to the edge also means an EMPTY result can clear the display.
  // The old `&& .length` guard existed because the value was wiped between
  // frames, which left an emptied probe-results.txt showing a stale surface.
  const bv = st?.bulk_versions;
  if (bv && bv.surface_points !== _lastSurfaceVersion) {
    _lastSurfaceVersion = bv.surface_points;
    surfacePoints.value = Array.isArray(st.surface_points) && st.surface_points.length
      ? st.surface_points : null;
    compGrid.value = null;   // grid belongs to the PREVIOUS points; new one lands in ~150 ms
    _lastGridVersion = bv.comp_grid;   // …so don't immediately re-apply the old one
  }
  if (bv && bv.comp_grid !== _lastGridVersion) {
    _lastGridVersion = bv.comp_grid;
    compGrid.value = (st.comp_grid && typeof st.comp_grid === "object") ? st.comp_grid : null;
  }
});

// Last bulk versions applied to the local refs — see the watcher above.
let _lastSurfaceVersion: number | undefined;
let _lastGridVersion: number | undefined;

/** ---------- Surface map probe results ---------- */
const surfacePoints = ref<[number, number, number][] | null>(null);
/** ---------- Compensation grid (from compensation.py) ---------- */
const compGrid = ref<{ x: number[]; y: number[]; zi: number[][]; method: number } | null>(null);

// One state per channel (UI-10): the owner knows whether a request is in
// flight, whether the answer was "nothing recorded yet" (a state, shown as
// an empty state — never a toast) or a real failure (shown with the reason
// and a Retry). Each request waits for ITS reply by req_id (#28): a newer
// request supersedes an older one, whose late answer is dropped.
type SurfaceLoad = "unknown" | "loading" | "empty" | "ready" | "error";
const surfaceState = reactive({
  points: "unknown" as SurfaceLoad, pointsError: null as string | null,
  grid: "unknown" as SurfaceLoad, gridError: null as string | null,
});
let _probeReq: string | null = null;
let _gridReq: string | null = null;
/** How long a bulk read waits for its reply before it says so (a file read). */
const BULK_REPLY_MS = 15_000;

/** Why a bulk read ended without data: its refusal, the closed connection,
 *  or no reply in time — never a guessed "empty". */
function bulkFailure(r: any): string {
  if (r) return r.error ?? "unknown error";
  return connected.value ? "no reply — Retry" : "connection lost";
}

function requestProbeResults() {
  const id = send({ cmd: "get_probe_results" });
  if (!id) return;
  _probeReq = id;
  surfaceState.points = "loading";
  void awaitReply(id, BULK_REPLY_MS).then((r) => {
    if (_probeReq !== id) return;             // superseded by a newer request
    _probeReq = null;
    if (r?.ok) {
      surfacePoints.value = Array.isArray(r.points) ? r.points : [];
      surfaceState.points = surfacePoints.value!.length ? "ready" : "empty";
      surfaceState.pointsError = null;
    } else {
      surfaceState.points = "error";
      surfaceState.pointsError = bulkFailure(r);
    }
  });
}

// Independent of the grid: a missing grid never blocks the points.
function requestCompGrid() {
  const id = send({ cmd: "get_comp_grid" });
  if (!id) return;
  _gridReq = id;
  surfaceState.grid = "loading";
  void awaitReply(id, BULK_REPLY_MS).then((r) => {
    if (_gridReq !== id) return;              // superseded by a newer request
    _gridReq = null;
    if (r?.ok) {
      compGrid.value = r.comp_grid ?? null;
      surfaceState.grid = r.comp_grid ? "ready" : "empty";
      surfaceState.gridError = null;
    } else {
      surfaceState.grid = "error";
      surfaceState.gridError = bulkFailure(r);
    }
  });
}

/** ---------- G-code stats watcher ---------- */
// Content is fetched over HTTP by lcncWs (see gcodeContent ref). Here we only
// track the stats payload that still rides inside the viewer_gcode frame.
watch(viewerGcode, (newGcode) => {
  gcodeStats.value = newGcode?.stats ?? null;
  gcodeViolations.value = newGcode?.violations ?? null;
  gcodeViolationsReason.value = newGcode?.violations_reason ?? null;
  gcodeViolationsTotal.value = newGcode?.violations_total ?? 0;
  gcodeWorldUnchecked.value = newGcode?.violations_world_unchecked ?? 0;
  gcodeProbeStops.value = parseProbeStops(newGcode?.probe_unpredicted);
  gcodeM600Text.value = m600StatsText(m600Events(gcodeProbeStops.value, newGcode?.toollen_table,
                                                 (newGcode?.stats?.unit as string) ?? "mm",
                                                 parseProbeNotes(newGcode?.probe_notes)),
                                      (newGcode?.stats?.unit as string) ?? "mm");
  gcodeKinsUnresolved.value = newGcode?.kins_flips_unresolved ?? 0;
  gcodeKinsCarrySpans.value = newGcode?.kins_carry_spans ?? 0;
  gcodeUnmarkedSubs.value = newGcode?.unmarked_subs ?? [];
  gcodeKinsEnd.value = newGcode?.kins_end_type ?? null;
  // New payload = program change or reparse — sub files may have been
  // edited, so the inline sub view must re-fetch (W5).
  clearSubfileCache();
});


</script>

<template>
  <div class="wrap stack-controls">
    <!-- ══ Header ══ -->
    <DisplayPart name="Header">
    <header class="hdr">
      <div class="title">LinuxCNC WebUI ({{ connLabel }})</div>
      <div class="hdrRight">
        <!-- ONE width whatever the time: the narrow header wraps by its
             items, and the clock's text moved by a pixel as its digits
             changed (hinting rounds figures apart). The hidden forms put
             every figure in every place (the scrub bar's rule). -->
        <div class="pill mono"><span class="stable-width"><span>{{ clockTime }}</span><span v-for="f in clockSizers" :key="f" class="alt" aria-hidden="true">{{ f }}</span></span></div>
        <div class="pill" :class="connected ? 'ok' : 'bad'">
          <span class="stable-width"><span :class="{ alt: !connected }">WS connected</span><span :class="{ alt: connected }">WS disconnected</span></span>
        </div>
        <!-- The configuration's name in EVERY LinuxCNC state; an error turns
             it red and the banner says it in words. Its text swapped to
             "LCNC error" once: the narrow header wraps by its content, the
             wider pill added a row and moved the banner and its Abort 14.7 px
             under real 150 % zoom at 900 × 1200 (central Abort: the Abort
             stays at one place in every state). Reserving the error label's
             width instead made the header a row taller in every state there. -->
        <div class="pill" :class="lcncError ? 'bad' : (configName ? 'ok' : '')"
             :title="lcncError ? 'LinuxCNC error — the banner says what' : undefined">{{ lcncLabelShown }}</div>
        <div class="pill" :class="armed ? 'armed' : 'disarmed'"><span class="stable-width"><span :class="{ alt: !armed }">ARMED</span><span :class="{ alt: armed }">DISARMED</span></span></div>
        <div v-if="gamepad.gamepadConnected.value" class="pill ok iconPill" :title="gamepad.gamepadName.value"><Gamepad2 :size="14" /></div>
        <div v-if="keyboardConfig.jogEnabled || keyboardConfig.buttonsEnabled" class="pill ok iconPill" title="Keyboard shortcuts active"><Keyboard :size="14" /></div>

        <div class="hdrBtns row-controls">
          <!-- Diagnostics, not operating states (design wave D5, K06): the
               clients and the latencies behind one labelled button. -->
          <DetailsPopover label="Connection details">
            <template #icon><Activity :size="22" /></template>
            <div class="popTitle">Connection</div>
            <dl class="detailsList">
              <dt>Clients</dt>
              <dd>{{ connectedClients.length }}</dd>
              <template v-for="c in connectedClients" :key="c.ip">
                <dt></dt><dd class="mono">{{ c.ip }}{{ c.armed ? ' · armed' : '' }}</dd>
              </template>
              <dt>Network</dt>
              <dd class="mono" title="Network latency">{{ connected && networkLatency != null ? fmtMs(networkLatency) : NO_VALUE }}</dd>
              <dt>Round trip</dt>
              <dd class="mono" title="Round-trip latency">{{ connected && latency != null ? fmtMs(latency) : NO_VALUE }}</dd>
            </dl>
          </DetailsPopover>
          <MachineBtn type="headerIcon" :warning="unreadCount > 0" :title="'Messages (' + messages.length + ')'" @click="messagesDialogOpen ? closeMessages() : openMessages()">
            <component :is="messagesLetter" :size="22" />
          </MachineBtn>
          <MachineBtn type="headerIcon" title="G-code Reference" @click="openGcodeRef()">
            <BookOpen :size="22" />
          </MachineBtn>
          <MachineBtn type="headerIcon" title="Settings" @click="openDialog('settings')">
            <Settings :size="22" />
          </MachineBtn>
          <MachineBtn type="headerIcon" :title="isFullscreen ? 'Exit Fullscreen' : 'Fullscreen'" @click="toggleFullscreen">
            <Shrink v-if="isFullscreen" :size="22" />
            <Expand v-else :size="22" />
          </MachineBtn>
          <!-- The one destructive header action: an icon alone is not
               identifiable on touch, so it carries a caption, BESIDE the icon
               (stacked it was the header's one tall button, 86 × 47 px beside
               38 × 34 — K06). -->
          <MachineBtn type="headerIcon" title="Shut Down LinuxCNC" @click="showShutdownConfirm = true">
            <PowerOff :size="22" />
            <span class="btn-label-sm">Shut Down</span>
          </MachineBtn>
        </div>
      </div>
    </header>
    </DisplayPart>

    <DisplayPart name="Banner">
    <div class="statusBanner" :class="{ 'banner-pulse': bannerFlashMode === 'pulse', 'banner-flash': bannerFlashMode === 'flash' }" :style="{ '--state-color': `var(${machineStateColor})` }">
      <div class="bannerContent" @click="openMessages">
        <!-- No <Transition>: it takes the old words away two animation
             frames later, and where none run any more they stood in front of
             the warning (Codex R808 MT-I287). The new words fade in by CSS. -->
        <!-- Every banner carries its recovery path — an operator must
             never have to guess whether waiting, a UI action, or a
             suite restart is the way out (no auto-recovery implied). -->
        <span v-if="bannerLine" :key="bannerLine.key" :class="bannerLine.tier === 'error' ? 'bannerError text-danger' : 'bannerWarn text-warn'"
              :title="bannerLine.detail">
          {{ bannerLine.text }}
        </span>
        <span v-else-if="previewRefresh" :key="'preview-refresh'" class="bannerProgress" :title="previewRefreshTitle">
          <span>Re-parsing · {{ previewRefreshLabel(previewRefresh.reason) }} · {{ previewRefreshFile }}{{ previewRefresh.queued ? ' · queued' : '' }}</span>
          <div class="progressTrack" :title="previewRefreshTimes"><div class="progressFill" :style="{ width: previewRefreshPct + '%' }"></div></div>
        </span>
        <span v-else-if="bannerMessage && !runLineOwnsBanner" :key="'msg'" :class="{ 'bannerError text-danger': bannerMessageKind <= 2 }">
          {{ bannerMessage }}
        </span>
        <span v-else :key="machineState">
          {{ machineStateLabel }}
        </span>
      </div>
      <div class="bannerActions row-controls">
        <!-- data-dialog-reachable: in Tab reach from inside an open dialog
             (modalRegistry focus scope, UI-D01) — the trip acknowledgement
             and the banner Abort, nothing else of the banner. -->
        <MachineBtn v-if="safetyTrip" type="bannerAck" data-dialog-reachable @click="acknowledgeSafetyTrip">Acknowledge</MachineBtn>
        <MachineBtn v-if="bannerLine?.key === 'preview-error' && activeFile" type="bannerReload" @click="loadFile(activeFile)">Reload program</MachineBtn>
        <MachineBtn v-if="bannerLine?.key === 'program-unconfirmed' && programUnconfirmed" type="bannerReload" @click="loadFile(programUnconfirmed)">Load program</MachineBtn>
        <MachineBtn v-if="machineState === 'unhomed'" type="bannerHome" @click="homeAll">Home All</MachineBtn>
        <MachineBtn v-if="needsRefresh || stoppedParts.length" type="bannerAction" @click="reloadPage">Refresh</MachineBtn>
        <!-- Always there, at ONE place beside the Abort: how many messages
             the center holds, until they are cleared (operator 2026-12-28 —
             it counted the unread ones and went away once they were read).
             Unread is said by the letter (closed; open once all are read) and the
             colour. The hidden form is the
             widest: a message that comes moves no button. -->
        <MachineBtn type="bannerAction" data-banner-messages :variant="unreadCount > 0 ? 'warn' : 'default'"
                    :aria-label="messagesLabel" @click="openMessages">
          <span class="messagesFace" aria-hidden="true">
            <span class="messagesWidest"><Mail :size="14" />888+<span class="messagesWord">messages</span></span>
            <span><component :is="messagesLetter" :size="14" /><template v-if="messages.length">{{ messages.length > 999 ? "999+" : messages.length }}</template><span class="messagesWord">{{ messagesWord }}</span></span>
          </span>
        </MachineBtn>
      </div>
      <!-- The Abort's OWN slot (central Abort): rendered in every state, the
           banner's last child, never shrinking — the transient actions
           shrink and whatever they need past their box lies UNDER it. It
           has the size of the other banner buttons (operator 2026-11-26). -->
      <div class="bannerAbortSlot">
        <MachineBtn ref="bannerAbortBtn" type="bannerAbort" data-banner-abort data-dialog-reachable
                    @click="pressBannerAbort" @keydown="onStopKeyRepeat" />
      </div>
    </div>
    </DisplayPart>

    <!-- ══ Content area — no outer Gate (button gates BG-01, package C):
         navigation, views, reading and the dialogs' close are open to a
         disarmed client; every action is gated by its own catalog gate or
         an inner <Gate>. The id is the dialogs' Teleport target. ══ -->
    <div class="content" id="content-dialog-area">
      <!-- ══ Left pane — 3D Viewer (always visible); in portrait the macro
           bar sits under it, in the same column (package 5, stage A) ══ -->
      <div class="viewerColumn stack-controls">
      <div class="viewerPane">
        <DisplayPart name="3D view">
        <ThreeViewer
          ref="viewerRef"
          :active="true"
          :g5xLabel="g5xLabel"
          :linearUnit="linearUnit"
          :activeFile="activeFile"
          :spindleActual="spindleActual"
          :spindleDirection="spindleDirection"
          :surfacePoints="surfacePoints"
          :compGrid="compGrid"
          :axes="axes"
          :trackMode="viewerTrackMode"
          @track-mode="setTrackMode"
          @open-sim-tab="requestTab('sim')"
          @scrub-line="scrubLine = $event"
          @scrub-start="scrubStart = $event"
          @scrub-back="scrubBack = $event"
          @collision-lines="collisionLines = $event"
        />
        </DisplayPart>
      </div>
      <DisplayPart name="Macro bar">
      <MacroBar v-if="isPortrait && macrosShown && macroBar.items.length" data-feature="macros" :items="macroBar.items" @run="runBarItem" />
      </DisplayPart>
      </div>

      <!-- ══ Right pane — Program / Probing tabs ══ -->
      <div ref="sidePaneEl" class="sidePane bordered-panel" :class="{ narrow: sideNarrow }">
        <DisplayPart name="Side panel">
        <TabPanel ref="contentTabPanel" :tabs="contentTabs" :modelValue="activeTab" label="Side panel" variant="main" :narrow="sideNarrow"
                  @update:modelValue="requestTab($event)">
          <template #bar>
            <MachineSelect v-if="activeTab === 'probe'" gate="tabSelect" name="probe-view"
                           aria-label="Probing procedure" v-model="probeView">
              <option v-for="v in probeViews" :key="v.id" :value="v.id">{{ v.label }}</option>
            </MachineSelect>
          </template>
          <template #gcode>
            <DisplayPart name="Program">
            <GcodePanel
              :activeFile="activeFile"
              :gcodeContent="gcodeContent"
              :programRevision="gcodeRevision"
              :programTextRevision="gcodeTextRevision"
              :programTextSource="gcodeTextSource"
              :programId="gcodeProgramId"
              :activeProgramId="activeProgramId"
              :linesBound="gcodeLinesBound"
              :textNote="previewWaitView.panel"
              :reloadOwn="reloadOwn"
              :gcodeStats="gcodeStats"
              :violationsTotal="gcodeViolationsTotal"
              :currentLine="gcodeLinesBound ? currentLine : null"
              :subName="gcodeLinesBound ? runSubName : null"
              :subView="gcodeLinesBound ? subExecState : null"
              :linesUntrustedReason="linesUntrustedReason"
              :scrubLine="linesUntrusted || !gcodeLinesBound ? null : scrubLine"
              :scrubStart="gcodeLinesBound ? scrubStart : null"
              :scrubBack="scrubBack"
              :collisionLines="gcodeLinesBound ? collisionLines : null"
              :isPaused="isPaused"
              :elapsed="elapsedDisplay"
              :optionalStop="optionalStopOn"
              :blockDelete="blockDeleteOn"
              :runFromLine="runFromLineEnabled"
              @loadFile="loadFile"
              @unloadFile="unloadFile"
              @cycleStart="cycleStart"
              @runFromLine="runFromLine"
              @cycleStep="cycleStep"
              @cyclePause="cyclePause"
              @cycleResume="cycleResume"
              @abort="fire({ cmd: 'abort' }, 'abort')"
              @toggleOptionalStop="toggleOptionalStop"
              @toggleBlockDelete="toggleBlockDelete"
              @openGcodeRef="(code: string) => openGcodeRef({ at: code })"
              @showStats="statsDialogOpen = true"
              @editingChange="gcodeEditActive = $event"
              @runLineChange="gcodeRunLine = $event"
            />
            </DisplayPart>
          </template>

          <template #probe>
            <DisplayPart name="Probing">
            <ProbePanel
              v-model:view="probeView"
              :views="probeViews"
              :heldNote="probeHeldNote"
              :narrow="sideNarrow"
              :linearUnit="linearUnit"
              :probing="st.probing === true"
              :probeTripped="st.probe_tripped === true"
              :probeInput="st.probe_input === true"
              :probedPosition="st.probed_position ?? null"
              :workPos="workPos"
              :probeResults="probeResults"
              :eoffsetZ="st.eoffset_z ?? null"
              :eoffsetEnabled="st.eoffset_enabled ?? null"
              :compUnanswered="compUnanswered"
              :compMethod="st.comp_method ?? null"
              :map="surfaceMap"
              :compGridVersion="st.comp_grid_version ?? 0"
              :surfacePoints="surfacePoints"
              :surfaceState="surfaceState"
              :surfaceLayerVisible="viewerLayers.surface"
              :canTilt="st.can_tilt === true"
              :tableTurned="st.table_turned === true"
              @toggleSurfaceLayer="(on: boolean) => { viewerLayers.surface = on; viewerRef?.setLayerVisible?.('surface', on); saveViewerDefaults({ ...loadViewerDefaults(), layers: { ...loadViewerDefaults().layers, surface: on } }); }"
              @abort="fire({ cmd: 'abort' }, 'abort')"
              @simTrip="send({ cmd: 'simulate_probe_trip' })"
              @setParams="fire({ cmd: 'set_params', sets: $event }, 'ready')"
              @runProbe="onRunProbe($event)"
              @runSurface="onRunSurface($event)"
              @getProbeResults="requestProbeResults"
              @getCompGrid="requestCompGrid"
              @setCompensation="requestCompToggle"
              @openTab="requestTab"
            />
            </DisplayPart>
          </template>

          <template #mdi>
            <DisplayPart name="MDI">
            <div class="mdiTab stack-controls">
              <!-- Machine actions (design wave D5): the line, Send, Abort last -->
              <div class="mdiRow actionGroup">
                <!-- v-model, like every other text field: one ref (mdiText) is the
                     line's single source — physical typing, the on-screen keys
                     (mdiTarget) and the history all write it. `:value` + `@input`
                     against MachineInput's own model left two writers on the
                     element and lost every typed character (review round 4,
                     UI-I11). Enter sends on keydown (onMdiKeydown). -->
                <MachineInput
                  ref="mdiInputRef"
                  gate="mdiText"
                  type="text"
                  class="mdiInput"
                  v-model="mdiText"
                  label="MDI command"
                  :session-owner="MDI_OWNER"
                  :session-open="openMdiSession"
                  @keydown="onMdiKeydown"
                  placeholder="MDI command (↑↓ history)"
                />
                <!-- UX-13: never the word "code" in this placeholder — Apple
                     Passwords (Firefox/macOS) read "G-code command" as a
                     verification-code field and popped up on every focus
                     (operator's variant test 2026-09-23). -->
                <!-- A hold bound to the line shown (operator 2026-11-27): a change
                     during the hold — typed, the history, another writer — sends
                     nothing; Enter in the line stays instant (onMdiKeydown) -->
                <MachineBtn type="mdi" :hold-key="mdiText" @click="handleMdiSend">Send</MachineBtn>
                <MachineBtn type="abort" class="actionEnd" @click="fire({ cmd: 'abort' }, 'abort')" />
              </div>
              <div class="mdiHistoryHeader">
                <span class="sub">History</span>
                <MachineBtn type="settingInlineMd" aria-label="Clear MDI history" title="Clear MDI history" @click="clearMdiHistory" :disabled="mdiHistory.length === 0">Clear</MachineBtn>
              </div>
              <div class="codeViewer mdiHistoryList scroll-thin fade-scroll">
                <div v-for="(entry, i) in mdiHistory" :key="entry.id"
                     class="codeLine"
                     :class="{ active: mdiHistoryIndex === i }"
                     @click="mdiText = entry.text">
                  <span class="lineContent"><span
                    v-for="(token, ti) in highlightGcode(entry.text)" :key="ti"
                    :class="'token-' + token.type">{{ token.text }}</span></span>
                </div>
                <div v-if="mdiHistory.length === 0" class="emptyState mdiHistoryEmpty">No history</div>
              </div>
            </div>
            </DisplayPart>
          </template>

          <template #offsets>
            <DisplayPart name="Offsets">
            <OffsetPanel
              :axes="axes"
              :g5xLabel="g5xLabel"
              :g92Offset="st.g92_offset ?? null"
              :toolOffset="st.tool_offset ?? null"
              :eoffsetZ="st.eoffset_z ?? null"
              :eoffsetEnabled="st.eoffset_enabled ?? null"
              :rotationXy="st.rotation_xy ?? null"
              :wcsTable="st.wcs_table ?? []"
              :linearUnit="linearUnit"
            />
            </DisplayPart>
          </template>

          <template #tools>
            <DisplayPart name="Tools">
            <div class="toolsTab stack-controls">
              <!-- The tab's pattern (design wave D5, UI-K05): the tool in the
                   spindle and the probe's state, the machine actions with Abort
                   last at the right edge, then the table's management. The
                   table's search row keeps --gap-controls from the head, as in
                   Program (the operator found it ON the action row, 0 px). -->
              <div class="panelHead toolsHead">
                <div class="panelObject">
                  <span class="label-muted md">In spindle</span>
                  <span class="toolInSpindle mono">{{ st.tool_number ? `T${st.tool_number}` : 'No tool loaded' }}</span>
                  <span v-if="st.tool_number && toolTableRef?.currentDescription" class="toolInSpindleDesc">{{ toolTableRef.currentDescription }}</span>
                  <div class="row-tight probeState">
                    <span class="statusDot" :class="probeIndicatorClass"></span>
                    <span class="label-muted md">Probe</span>
                    <span class="statusDot" :class="probeStatusClass"></span>
                    <span class="label-muted md mono">{{ probeStatus }}</span>
                    <MachineBtn v-if="isDev" type="simTrip" @click="send({ cmd: 'simulate_probe_trip' })">Sim Trip</MachineBtn>
                  </div>
                </div>
                <!-- ONE action row (operator 2026-10-02): the machine actions with
                     Abort beside them on the left, the management behind More at
                     the right end (MoreMenu.vue) -->
                <div class="actionGroup">
                  <!-- Holds bound to their target (M7): the tool in the spindle and,
                       for Unload, the route (M600 at the setter or the plain change) -->
                  <MachineBtn v-if="toolsetterShown" data-feature="toolsetter" type="toolMeasure" :hold-key="`measure:T${st.tool_number ?? 0}`"
                              :disabled="!st.tool_number || !toolsetter.ok" :reason="!st.tool_number ? 'No tool loaded' : toolsetterReason" @click="measureAuto">Measure Current</MachineBtn>
                  <MachineBtn type="toolUnload" :hold-key="`unload:T${st.tool_number ?? 0}:${unloadUsesToolsetter ? 'm600' : 'change'}`" title="Hold to unload"
                              :disabled="unloadUsesToolsetter && !toolsetter.ok" :reason="toolsetterReason" @click="unloadTool">Unload</MachineBtn>
                  <MachineBtn type="abort" @click="fire({ cmd: 'abort' }, 'abort')" />
                  <MoreMenu class="actionEnd" label="More tool actions">
                    <MachineBtn type="toolOp" @click="toolTableRef?.openAdd()">New</MachineBtn>
                    <!-- ONE files toggle (N82): pressed while the library browser shows -->
                    <MachineBtn type="fileBrowse" :selected="!!toolTableRef?.showImportBrowser" :aria-pressed="!!toolTableRef?.showImportBrowser"
                                :disabled="toolTableRef?.importBusy" @click="toolTableRef?.toggleImportBrowser()">Files</MachineBtn>
                    <MachineBtn type="fileBrowse" :disabled="toolTableRef?.importBusy" @click="toolTableRef?.uploadLibrary()">Upload</MachineBtn>
                    <!-- LinuxCNC asked to load the table FILE (TF-2): always here; a press compares, its dialog asks -->
                    <MachineBtn type="fileBrowse" :disabled="!!toolTableRef?.loadClosed" :reason="toolTableRef?.loadClosed ?? undefined"
                                @click="toolTableRef?.openLoad()">Load table</MachineBtn>
                    <MachineBtn type="fileDownload" @click="toolTableRef?.downloadTable()">Download</MachineBtn>
                  </MoreMenu>
                </div>
              </div>
              <ToolTablePanel
                ref="toolTableRef"
                :active="activeTab === 'tools'"
                :currentTool="st.tool_number ?? null"
                :iniFilename="ini.ini_filename ?? null"
                :linearUnit="linearUnit"
              />
            </div>
            </DisplayPart>
          </template>
          <template #sim>
            <DisplayPart name="Sim">
            <SimPanel />
            </DisplayPart>
          </template>
          <template #macros>
            <DisplayPart name="Macros">
            <MacrosPanel ref="macrosPanelRef" :bar-names="macroBarDraft" :held-note="heldTab === 'macros' ? heldTabNote : null"
                         @run="runMacroFile" @update-bar="setMacroBar" />
            </DisplayPart>
          </template>
        </TabPanel>
        </DisplayPart>

        <DisplayPart name="Discard dialog">
        <DialogFrame v-if="tabLeaveAsk" kind="confirm" title="Discard changes?" @close="tabLeaveAsk = null">
          <div class="dialogBody">{{ tabLeaveAsk.what }} has unsaved changes. This cannot be undone.</div>
          <template #actions>
            <MachineBtn type="dialogCancel" @click="tabLeaveAsk = null">Keep editing</MachineBtn>
            <MachineBtn type="dialogDanger" @click="confirmTabLeave">Discard</MachineBtn>
          </template>
        </DialogFrame>
        </DisplayPart>

        <!-- Program stats dialog -->
        <DisplayPart name="Program stats">
        <DialogFrame v-if="statsDialogOpen && gcodeStats" kind="info" size="md" box-class="statsDialog"
                     title="Program Stats" close-label="Close program stats" @close="statsDialogOpen = false">
            <div class="dialogContent stack-sections scroll-thin fade-scroll">
              <StatsDonut :stats="gcodeStats" />

              <div class="sep"></div>

              <div class="stack-controls">
                <div class="sub">Time</div>
                <div class="statsGrid">
                  <span class="statsLabel">Estimated</span>
                  <span class="statsValue mono">{{ fmtDuration(gcodeStats.totalTime) }}</span>
                  <span class="statsLabel">Feed</span>
                  <span class="statsValue mono">{{ fmtDuration(gcodeStats.feedTime) }}</span>
                  <span class="statsLabel">Rapid</span>
                  <span class="statsValue mono">{{ fmtDuration(gcodeStats.rapidTime) }}</span>
                </div>
              </div>

              <div class="sep"></div>

              <div class="stack-controls">
                <div class="sub">Distance</div>
                <div class="statsGrid">
                  <span class="statsLabel">Rapid</span>
                  <span class="statsValue mono">{{ fmtDist(gcodeStats.rapidDist, gcodeStats.unit) }} ({{ gcodeStats.rapidMoves }})</span>
                  <span class="statsLabel">Linear</span>
                  <span class="statsValue mono">{{ fmtDist(gcodeStats.linearDist, gcodeStats.unit) }} ({{ gcodeStats.linearMoves }})</span>
                  <span class="statsLabel">Arc</span>
                  <span class="statsValue mono">{{ fmtDist(gcodeStats.arcDist, gcodeStats.unit) }} ({{ gcodeStats.arcMoves }})</span>
                </div>
              </div>

              <div class="sep"></div>

              <div class="stack-controls">
                <div class="sub">Tools &amp; Feeds</div>
                <div class="statsGrid">
                  <span class="statsLabel">Tool Changes</span>
                  <span class="statsValue mono">{{ gcodeStats.toolChanges }}</span>
                  <span class="statsLabel">Tools Used</span>
                  <span class="statsValue mono">{{ gcodeStats.toolsUsed.length ? gcodeStats.toolsUsed.map(t => 'T' + t).join(', ') : 'None' }}</span>
                  <span class="statsLabel">Feed Rates</span>
                  <span class="statsValue mono">{{ gcodeStats.feedRates.length ? gcodeStats.feedRates.join(', ') : 'None' }}</span>
                  <span class="statsLabel">File Size</span>
                  <span class="statsValue mono">{{ fmtSize(gcodeStats.fileSize) }}</span>
                  <span class="statsLabel">Soft Limits</span>
                  <span class="statsValue val-status" :class="softLimitStatus.cls">
                    {{ softLimitStatus.text }}
                  </span>
                  <template v-if="gcodeM600Text">
                    <span class="statsLabel">Tool Lengths<HelpIcon label="Tool lengths">Each M600 measurement in order: the table length the preview assumes (never measured), or not predicted.</HelpIcon></span>
                    <span class="statsValue mono">{{ gcodeM600Text }}</span>
                  </template>
                  <template v-if="kinsFlipStatus">
                    <!-- The why of a stats row is a HelpIcon on its label, never
                         only a title (design wave D1, UI-N32). -->
                    <span class="statsLabel">Kins Frames<HelpIcon label="Kins frames">Unresolved: no model for a kinematics switch, geometry uncorrected. Carried: corrected assuming untouched axes held.</HelpIcon></span>
                    <span class="statsValue val-status" :class="kinsFlipStatus.cls">
                      {{ kinsFlipStatus.text }}
                    </span>
                  </template>
                  <template v-if="gcodeKinsEndMode !== 0">
                    <span class="statsLabel">Kinematics at End<HelpIcon label="Kinematics at end">M2 keeps this kinematics mode — Cycle Start stays refused until the Machine frame is selected.</HelpIcon></span>
                    <span class="statsValue val-status warn">
                      {{ gcodeKinsEndMode === 1 ? 'TCP' : gcodeKinsEndMode === 2 ? 'TOOL (plane)' : 'unsupported' }} — not restored before M2 ({{ gcodeKinsEndMode === 2 ? 'add G69, or select the Machine frame' : 'select the Machine frame' }})
                    </span>
                  </template>
                  <template v-if="previewRefusal">
                    <span class="statsLabel">Parse<HelpIcon label="Parse">The preview refused this line from the machine's live state — a run would refuse it too.</HelpIcon></span>
                    <span class="statsValue val-status warn">
                      refused — {{ previewRefusal.text }}
                    </span>
                  </template>
                  <template v-if="gcodeUnmarkedSubs.length">
                    <span class="statsLabel">Line Tracking<HelpIcon label="Line tracking">Subroutines without WEBUI_SUB markers — the line highlight may be off during their moves.</HelpIcon></span>
                    <span class="statsValue val-status muted">
                      {{ gcodeUnmarkedSubs.map(n => n + '.ngc').join(', ') }} unmarked
                    </span>
                  </template>
                </div>
              </div>
            </div>
        </DialogFrame>
        </DisplayPart>
      </div>

      <!-- Dialogs — inside content area so strip stays accessible beneath -->

      <!-- Settings dialog -->
      <DisplayPart name="Settings">
      <DialogFrame v-if="settingsDialogOpen" kind="host" size="lg" full wide title="Settings" close-label="Close settings"
                   initial-focus="button.selected" @close="closeSettings">
          <div class="dialogContent">
            <SettingsPanel
              ref="settingsPanelRef"
              :linearUnit="linearUnit"
              :gamepadConnected="gamepad.gamepadConnected.value"
              :gamepadName="gamepad.gamepadName.value"
              :gamepadConfig="gamepadDraft"
              :gamepadMappingSource="gamepad.gamepadMappingSource.value"
              @setLayerOnTop="(l: OnTopLayer, on: boolean) => viewerRef?.setLayerOnTop?.(l, on)"
              @setProjection="(p: Projection) => { viewerProjection = p; setProjection(p); }"
              @setTrackMode="applyTrackMode"
              @toggleLayer="(l: Layer, on: boolean) => { viewerLayers[l] = on; viewerRef?.setLayerVisible?.(l, on); }"
              :keyboardConfig="keyboardDraft"
              @setKeyboardConfig="setKeyboardConfig"
              @setGamepadConfig="setGamepadConfig" />
          </div>
      </DialogFrame>
      </DisplayPart>

      <!-- Closing Settings over a local draft (UI-K16) — the tool editor's ask. -->
      <DisplayPart name="Settings discard dialog">
      <DialogFrame v-if="settingsDiscard" kind="confirm" title="Discard changes?" danger @close="settingsDiscard = null">
        <div class="dialogBody">{{ settingsDiscard.what }}</div>
        <template #actions>
          <MachineBtn type="dialogCancel" @click="settingsDiscard = null">Keep editing</MachineBtn>
          <MachineBtn type="dialogDanger" @click="confirmSettingsDiscard">Discard</MachineBtn>
        </template>
      </DialogFrame>
      </DisplayPart>

      <!-- G-code reference dialog -->
      <DisplayPart name="G-code reference">
      <GcodeReferenceDialog :open="gcodeRefOpen" :at="gcodeRefAt" :active="gcodeRefActive" :activeCodes="activeCodeWords"
        @close="gcodeRefOpen = false" />
      </DisplayPart>

      <!-- Messages dialog (operator 2026-10-04: like the reference and the
           Macros tab — search, one filter, a sortable head, the trash) -->
      <DisplayPart name="Messages">
      <MessagesDialog v-if="messagesDialogOpen" :messages="messages" :banner="bannerLine"
                      @close="closeMessages" @dismiss="dismissMessage" @clear-all="clearMessagesAsk = true"
                      @copy="copyToClipboard" />
      </DisplayPart>

      <!-- Clear All asks first (N47): the message center is the protocol. -->
      <DisplayPart name="Clear messages dialog">
      <DialogFrame v-if="clearMessagesAsk" kind="confirm" title="Clear all messages?" danger @close="clearMessagesAsk = false">
        <div class="dialogBody">All {{ messages.length }} messages leave the log. This cannot be undone.</div>
        <template #actions>
          <MachineBtn type="dialogCancel" @click="clearMessagesAsk = false">Cancel</MachineBtn>
          <MachineBtn type="dialogDanger" @click="clearAllMessages(); clearMessagesAsk = false">Clear All</MachineBtn>
        </template>
      </DialogFrame>
      </DisplayPart>

      <!-- Safety confirmation dialogs — z-index 1010 to always appear above other dialogs -->
      <!-- Both actions are machine actions: focus starts on the container, so
           no button sits under Enter / Space (Anhang B); Abort is the cancel
           side, left (N40). -->
      <DisplayPart name="Tool change dialog">
      <DialogFrame v-if="toolChangeRequested" kind="flow" initial-focus="container"
                   :title="!toolChangeTool ? 'Remove Tool from Spindle' : 'Load Tool into Spindle'">
          <div class="dialogBody">
            <template v-if="toolChangeTool">
              <strong>T{{ toolChangeTool }}</strong><template v-if="st.tool_change_info"> D{{ fmtNum(st.tool_change_info.D, 3) }} Z{{ fmtNum(st.tool_change_info.Z, 3) }}</template><br>
              <template v-if="st.tool_change_info?.description">{{ st.tool_change_info.description }}<br></template>
              Insert tool and press Confirm
            </template>
            <template v-else>
              Remove tool and press Confirm
            </template>
            <div v-if="confirmRefusal" class="statusNote error" role="alert">{{ confirmRefusal }}</div>
          </div>
          <template #actions>
            <MachineBtn type="abort" @click="fire({ cmd: 'abort' }, 'abort')" />
            <MachineBtn :key="toolChangeConfirmKey" type="toolChangeConfirm" :disabled="!toolChangeRequested || !!confirmSent"
                        :reason="confirmSent ? 'Confirmation sent — waiting for the controller' : undefined"
                        @click="confirmToolChange">{{ confirmSent ? 'Confirming…' : 'Confirm' }}</MachineBtn>
          </template>
      </DialogFrame>
      </DisplayPart>

      <!-- A program at its end leaves the question to whoever is armed: an observer keeps the page. -->
      <DisplayPart name="Compensation question">
      <CompAskDialog v-if="compAsk && (!atRest(compAsk) || armed)" :ask="compAsk" :eoffsetZ="st.eoffset_z ?? null"
                     :canTilt="st.can_tilt === true" :linearUnit="linearUnit" :send="answerCompAsk" @abort="fire({ cmd: 'abort' }, 'abort')" />
      </DisplayPart>

      <DisplayPart name="Macro dialog">
      <DialogFrame v-if="macroParamDialog" kind="form" size="md" :title="macroParamDialog.title">
          <div class="dialogContent">
            <!-- A macro FILE (package 5): its header's parameters, numbers with
                 their range and unit, read live from the gateway's list
                 (UI-DI08): saved or deleted by another client while open, it
                 shows the new state — a deleted one has nothing left to run -->
            <div v-if="dialogFileBlock" class="statusNote warn" role="alert">{{ dialogFileBlock }}</div>
            <div v-if="dialogFile" class="formGrid">
              <FormField v-for="p in dialogFile.params" :key="p.key" :label="p.label"
                         :unit="macroParamUnit(p.unit, dialogFile.units)">
                <template #default="{ input }">
                  <MachineInput
                    v-bind="input"
                    gate="macroParam"
                    type="number"
                    :min="p.min ?? undefined"
                    :max="p.max ?? undefined"
                    :integer="p.integer"
                    :context="`${dialogFile.title ?? dialogFile.name} · ${p.label}`"
                    v-model="macroParamDialog.values[p.key]"
                  />
                </template>
              </FormField>
            </div>
            <p v-for="(line, i) in dialogFile?.description ?? []" :key="i" class="settingDesc">{{ line }}</p>
            <code v-if="dialogFile" class="macroPreview">{{ dialogFile.name }}.ngc</code>
          </div>
          <template #actions>
            <MachineBtn type="dialogCancel" @click="macroParamDialog = null">Cancel</MachineBtn>
            <!-- A hold bound to the macro, its command and these values: an edit
                 or a save from another client during the hold cancels it -->
            <MachineBtn type="macroExecute" class="macroExecute"
                        :hold-key="macroExecuteKey()" :disabled="!!dialogFileBlock || !features.macros || (dialogFile?.frame === 'machine' && !permissions.machineFrame)"
                        :reason="dialogFileBlock ?? (!features.macros ? featureOffReason('macros') : dialogFile?.frame === 'machine' && !permissions.machineFrame ? permissionReasons.machineFrame ?? 'Machine frame only' : undefined)"
                        @click="confirmMacroParams">Execute</MachineBtn>
          </template>
      </DialogFrame>
      </DisplayPart>

      <!-- The start question (start message): opened by the gateway's ask,
           held through the press that caused it -->
      <DisplayPart name="Start dialog">
      <StartCheckDialog v-if="startAskView" :title="startAskView.title" :help="START_ASK_HELP"
                        :lines="startAskView.lines" :consequence="startAskView.consequence"
                        :label="startAskView.label" :labels="startAskView.labels" :type="startAskView.type"
                        :hold-key="startAskView.holdKey"
                        @cancel="startAttempts.cancel()" @confirm="confirmStartAsk" />
      </DisplayPart>

      <DisplayPart name="Shut down dialog">
      <DialogFrame v-if="showShutdownConfirm" kind="flow" title="Shut Down LinuxCNC?" danger>
        <div class="dialogBody">This will stop all motion and exit LinuxCNC.</div>
        <template #actions>
          <MachineBtn type="dialogCancel" @click="showShutdownConfirm = false">Cancel</MachineBtn>
          <MachineBtn type="shutdown" @click="send({ cmd: 'shutdown' }); showShutdownConfirm = false">Shut Down</MachineBtn>
        </template>
      </DialogFrame>
      </DisplayPart>

      <DisplayPart name="Compensation dialog">
      <DialogFrame v-if="compConfirmPending !== null" kind="flow"
                   :title="compConfirmPending ? 'Enable surface compensation?' : 'Disable surface compensation?'">
          <div class="dialogBody">
            <template v-if="compConfirmPending">
              Z axis will move based on the surface compensation map.<br>
              <template v-if="compMap">Measured heights: <strong>{{ measuredZ(compMap, linearUnit === "inch") }} {{ linearUnit }}</strong>.<br></template>
              Ensure tool is clear of the workpiece.
              <div v-for="n in compMapNotes" :key="n" class="statusNote warn">{{ n }}</div>
            </template>
            <template v-else-if="st.eoffset_z != null">
              Z axis will move by approximately
              <strong>{{ fmtQty(st.eoffset_z * -1, linearUnit) }}</strong>.<br>
              Ensure tool is clear of the workpiece.
            </template>
            <template v-else>
              <!-- eoffset_z not yet delivered (cold start / reader stale): a
                   synthetic 0.0000 here would tell the operator "no move"
                   right before a real Z move. Say we don't know instead. -->
              Z axis will move by an <strong>unknown</strong> amount — the
              current Z offset has not been reported by the gateway.<br>
              Ensure tool is clear of the workpiece.
            </template>
          </div>
          <template #actions>
            <MachineBtn type="dialogCancel" @click="cancelCompToggle">Cancel</MachineBtn>
            <MachineBtn v-if="compConfirmPending" type="dialogReady" @click="switchComp">Enable</MachineBtn>
            <MachineBtn v-else type="dialogIdle" @click="switchComp">Disable</MachineBtn>
          </template>
      </DialogFrame>
      </DisplayPart>
    </div><!-- /content -->

    <!-- ══ Macro Bar — landscape: a row under the content (portrait: in the
         viewer column above) ══ -->
    <DisplayPart name="Macro row">
    <MacroBar v-if="!isPortrait && macrosShown && macroBar.items.length" data-feature="macros" :items="macroBar.items" @run="runBarItem" />
    </DisplayPart>

    <!-- ══ Bottom Action Strip — SafetyStrip first and sticky; every control
         gated by its own catalog gate (no outer Gate, BG-01) ══ -->
    <div ref="stripEl" class="strip bordered-panel scroll-thin" tabindex="-1">
      <DisplayPart name="Safety">
      <!-- its slot holds no value of App's: nothing that fails up here takes the three keys away -->
      <SafetyStrip
        @arm="arm"
        @estop="sendEstop"
        @estop-reset="sendEstopReset"
        @machine-on="fire({ cmd: 'machine_on' }, 'safety')"
        @machine-off="powerOff"
      >
        <template #info>
          <DisplayPart name="Machine info">
          <SafetyInfo
            v-if="!safetyCompact"
            :isHomed="isHomed"
            :isTeleop="isTeleop"
            :taskMode="taskMode"
            :interpState="interpState"
            :feedOverride="feedOverrideValue"
            :spindleOverride="spindleOverrideValue"
            :rapidOverride="rapidOverrideValue"
            :gcodes="activeGcodes"
            :mcodes="activeMcodes"
            :elapsed="elapsedDisplay"
            @open-active-codes="openGcodeRef({ active: true })"
          />
          </DisplayPart>
        </template>
      </SafetyStrip>
      </DisplayPart>

      <DisplayPart name="Jog">
      <JogStrip
        v-show="stripVis('jog')"
        data-strip="jog"
        :axes="axes"
        :jogVel="shownJogVel"
        :angularJogVel="shownAngularJogVel"
        :linearUnit="linearUnit"
        :jogIncrement="jogIncrement"
        :iniIncrements="iniIncrements"
        :kinsType="liveKinsType"
        :kinsMode="kinsMode"
        :twpCapable="twpCapable"
        :twpDefined="st.twp_defined ?? null"
        :twpStale="twpStale"
        :twpOriented="twpOriented"
        :frameAct="setKinsMode"
        :jogDisabled="!permissions.jog"
        :taskMode="taskMode"
        :jointJog="jointJog"
        :homed="isHomed"
        :limitState="limitState"
        :moveOff="moveOff"
        :tiltRefusal="st.tilt_refusal"
        @update:jogIncrement="preselect.choose('jogIncrement', $event)"
        @navigate="stopJogOnNavigation"
        :controllerError="controllerError"
        :modeAct="setTaskMode"
      />
      </DisplayPart>

      <DisplayPart name="Setup">
      <SetupStrip
        v-show="stripVis('setup')"
        data-strip="setup"
        :axes="axes"
        :workPos="workPos"
        :homedJoints="homedJoints"
        :homeAxes="homeAxes"
        :isHomed="isHomed"
        :g5xLabel="g5xLabel"
        :kinsType="liveKinsType"
        :kinsMode="kinsMode"
        :twpCapable="twpCapable"
        :twpActive="st.twp_active ?? null"
        :twpDefined="st.twp_defined ?? null"
        :twpStale="twpStale"
        :twpOriented="twpOriented"
        :twpDatumMoved="twpDatumMoved"
        :twpOffDatum="twpOffDatum"
        :g5xIndex="st.g5x_index ?? null"
        :entryOpen="stripLayout.numOwner === 'setup'"
        @twpOrient="twpReorient"
        @twpCapture="twpCapture"
        @twpClear="twpClear"
        @homeAll="homeAll"
        @unhomeAll="unhomeAll"
        @homeAxis="homeAxis"
        @unhomeAxis="unhomeAxis"
        @setAxis="setAxis"
        @setAll="setAll"
        :wcsAct="setG5x"
        @goToG30="fire({ cmd: 'mdi', text: 'O<go_to_g30> CALL' }, 'machineFrame')"
        @goToHome="fire({ cmd: 'mdi', text: 'O<go_to_home> CALL' }, 'machineFrame')"
        @goToZero="fire({ cmd: 'go_to_zero' }, 'goZero')"
      />
      </DisplayPart>

      <!-- Text/code keyboard: replaces every strip section except
           SafetyStrip while a text session is open (MDI line, editor,
           search/description fields) — none of them are usable mid-typing,
           and the active WCS stays visible in the HUD. SafetyStrip is
           pinned first and the strip never centres, so Safety stays where
           it is when the keyboard swaps in/out (stripLayout). -->
      <DisplayPart name="Text keyboard">
      <TextKeypadStrip v-if="heldHelper === 'text' && shownHelper === 'text'" :axes="axes" />
      <div v-else-if="heldHelper === 'text' && helperPlace?.at === 'text'" class="stripHelperPlace" aria-hidden="true" :style="helperPlace.style"></div>
      </DisplayPart>

      <DisplayPart name="Speeds">
      <SpeedsStrip
        v-show="stripVis('speeds')"
        data-strip="speeds"
        :axes="axes"
        :jogVel="jogVel"
        :angularJogVel="angularJogVel"
        :defaultJogVel="defaultJogVel"
        :defaultAngularJogVel="defaultAngularJogVel"
        :linearUnit="linearUnit"
        :run="lcncRun"
        :minJogVel="minJogVel"
        :maxJogVel="maxJogVel"
        :minAngularJogVel="minAngularJogVel"
        :maxAngularJogVel="maxAngularJogVel"
        :feed="feedShown"
        :spindle="spindleShown"
        :rapid="rapidShown"
        :feedPending="feedPending"
        :spindlePending="spindlePending"
        :rapidPending="rapidPending"
        :feedOvrEnabled="feedOvrEnabled"
        :spindleOvrEnabled="spindleOvrEnabled"
        :rapidOvrAvailable="rapidOvrAvailable"
        :feedOvrReason="feedOvrReason"
        :spindleOvrReason="spindleOvrReason"
        :rapidOvrReason="RAPID_OVR_REASON"
        :maxFeedOverride="maxFeedOverride"
        :minSpindleOverride="minSpindleOverride"
        :maxSpindleOverride="maxSpindleOverride"
        @update:jogVel="setJogVel"
        @update:angularJogVel="setAngularJogVel"
        @jogDraft="(which, v) => jogDraft[which] = v"
        @override="setOverride"
      />
      </DisplayPart>

      <DisplayPart name="Spindle">
      <SpindleStrip
        v-show="stripVis('spindle')"
        data-strip="spindle"
        :isForward="isForward"
        :isReverse="isReverse"
        :isSpinning="isSpinning"
        :commandedRpm="commandedRpm"
        :rpmInput="rpmInput"
        :minSpindleSpeed="minSpindleSpeed"
        :maxSpindleSpeed="maxSpindleSpeed"
        :floodOn="floodOn"
        :mistOn="mistOn"
        @spindleFwd="spindleForward"
        @spindleRev="spindleReverse"
        @spindleStop="spindleStop"
        @spindleIncrease="spindleIncrease"
        @spindleDecrease="spindleDecrease"
        @update:rpmInput="setRpmPreselect"
        @toggleFlood="toggleFlood"
        @toggleMist="toggleMist"
      />
      </DisplayPart>

      <!-- Number keypad: swaps in like the G-code keypad, but keeps the
           section that owns the edited field visible (see stripVis). Last in
           DOM so it renders directly right of whichever section survives. -->
      <DisplayPart name="Number keypad">
      <NumberKeypadStrip v-if="keypadState.open && (keypadState.locked || heldHelper === 'number')" v-show="!keypadState.locked" />
      <!-- The keypad's place while a press holds the strip (helperPlace) -->
      <div v-else-if="heldHelper === 'number' && helperPlace?.at === 'number'" class="stripHelperPlace" aria-hidden="true" :style="helperPlace.style"></div>
      </DisplayPart>

      <!-- Scroll-edge affordance: fades in at the far edge while strip
           sections are scrolled out of view (strip-more class, JS-toggled).
           SafetyStrip pins the near edge, so only the far edge needs it. -->
      <div class="stripFade" aria-hidden="true"></div>
    </div><!-- /strip -->

    <!-- The app-wide floating hint and keyboard glyph (single instances). -->
    <DisplayPart name="Hints">
    <FloatingOverlays />
    </DisplayPart>
    <!-- the last thing this template updates (displayGuard.ts) -->
    <span hidden data-display-part="app" :data-display-beat="displayBeat"></span>
  </div>
</template>
<style scoped>
.wrap {
  height: 100%;
  box-sizing: border-box;
  padding: var(--gap-controls);
  font-family: var(--font-sans);
}

.content {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: row;
  gap: var(--gap-controls);
  overflow: hidden;
  position: relative; /* containing block for dialogs */
}

.viewerColumn {
  /* the display alarm's place (displayGuard.ts, #display-stopped) */
  position: relative;
  flex: 1;
  min-width: var(--panel-min-w);
  min-height: 0;
}
.viewerPane {
  flex: 1;
  min-height: 0;
}


.sidePane {
  width: var(--panel-min-w-wide);
  flex-shrink: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  position: relative;
  padding: var(--gap-controls);
  border-radius: var(--radius-container);
}


/* Programmatic focus target (the keypad's fallback when the field that
   opened it is gone): no ring — that focus operates nothing. */
.strip:focus { outline: none; }

.strip {
  display: flex;
  /* Auto height, sized by the fixed --strip-section-h sections: the
     scrollbar band height is UA-defined (Chromium ignores
     ::-webkit-scrollbar once scrollbar-width is set → ~10px; Firefox thin
     ~12px; macOS overlay 0), so any layout that carves the section budget
     out of a fixed strip height clips content on some engines. Here the
     band (when reserved) grows the strip outward and the viewer pane
     absorbs the difference — the content budget never varies. */
  flex-shrink: 0;
  /* no left padding: the sticky SafetyStrip carries it (see .safetyStrip) —
     scroller padding would form a bleed-through gutter beside the stuck
     element */
  padding: var(--gap-controls) var(--gap-controls) var(--gap-controls) 0;
  gap: var(--gap-controls);
  /* ALWAYS reserve the horizontal scrollbar band (WP4, review B): with
     `auto`, opening the number keypad hides every non-owner section, the
     overflow disappears, the band (8–11 px, UA-defined) goes with it and
     the strip gets shorter — the viewer pane grew every time the keypad
     opened. `scroll` keeps the band whether or not there is overflow, so
     the strip's height is invariant across keypad/keyboard swaps.
     (scrollbar-gutter only reserves the BLOCK-axis band — it cannot fix
     this axis.) The e2e layout gate injects `auto` as a negative control. */
  overflow-x: scroll;
  overflow-y: hidden;
  border-radius: var(--radius-container);
}
/* The sections start at the left in every state (operator 2026-10-29):
   Safety never moves, an input helper starts directly right of it (the
   number keypad right of its owner section), and free room stays at the
   far end. The strip used to CENTRE what fitted — opening a helper hid the
   other sections and pushed Safety ~550 px right, the press that closed
   the helper brought them back and Safety left under the finger before the
   click (Disarm, E-Stop, Power did nothing; safety-during-edit.spec). */
.strip > * + * {
  border-left: 1px solid var(--border-subtle);
  padding-left: var(--gap-controls);
}

/* A closed helper's place while a press holds the strip (helperPlace):
   an empty box of its measured border-box size — the divider rule above
   gives it the helper's own edge. */
.strip > .stripHelperPlace { flex: 0 0 auto; }

/* Scroll-edge fades — signal that more sections exist beyond an edge.
   Zero-width sticky children; the gradient hangs inward over the content.
   The strip needs only the far edge (SafetyStrip pins its near edge); the
   macro bar's own fades live in MacroBar.vue. */
.strip > .stripFade {
  position: sticky;
  flex: 0 0 0px;
  align-self: stretch;
  border-left: none;   /* exempt from the .strip > * + * divider */
  padding-left: 0;
  opacity: 0;
  transition: opacity 0.2s;
  pointer-events: none;
  z-index: var(--z-raised);
  /* zero width, and no gap before it either: the strip's gap in front of
     the fade was 8 px of empty strip at its end (plan leiste-tastatur S1) */
  margin-left: calc(-1 * var(--gap-controls));
}
.strip > .stripFade { right: 0; }
.strip > .stripFade::before {
  content: "";
  position: absolute;
  top: 0;
  bottom: 0;
  width: calc(2 * var(--gap-panel) + var(--gap-controls));
  /* Solid paint + alpha mask with the same eased curve as .fade-scroll
     (style.css) — NOT a color gradient; see the mask rationale there
     (macOS Firefox color management renders gradient ramps unevenly). */
  background: var(--panel);
}
/* Hang past the sticky element by the scroller's edge padding: sticky is
   confined to the CONTENT box, but scrolled content stays visible through
   the padding and radius region — without this the fade stops 8px short
   of the visible edge. */
.strip > .stripFade::before {
  right: calc(-1 * var(--gap-controls));
  -webkit-mask-image: linear-gradient(to right,
    transparent 0%, rgba(0, 0, 0, 0.15) 40%, rgba(0, 0, 0, 0.45) 70%,
    rgba(0, 0, 0, 0.8) 88%, black 100%);
  mask-image: linear-gradient(to right,
    transparent 0%, rgba(0, 0, 0, 0.15) 40%, rgba(0, 0, 0, 0.45) 70%,
    rgba(0, 0, 0, 0.8) 88%, black 100%);
}
.strip.strip-more > .stripFade {
  opacity: 1;
}

.hdr {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-shrink: 0;
  gap: var(--gap-section);
}

.hdrRight {
  display: flex;
  flex-wrap: wrap;
  gap: var(--gap-tight);
  align-items: center;
  justify-content: flex-end;
}
.hdrBtns { flex-shrink: 0; }

.title {
  font-size: var(--fs-2xl);
  font-weight: var(--fw-bold);
}

.pill {
  padding: 6px 10px;
  border-radius: var(--radius-pill);
  font-size: var(--fs-base);
  border: 1px solid var(--border);
  user-select: none;
  background: color-mix(in oklab, var(--panel) 80%, transparent);
  color: var(--fg);
}
/* An icon-only pill (keyboard, gamepad) is ONE centred row: its SVG sat on
   the text baseline — 2.5 px above the middle and 1 px taller than the text
   pills (operator, 2026-09-26). The zero-width strut gives it the text
   pills' line box, so every pill is one height. Text pills stay inline: a
   flex row drops the space in "Net 1 ms". */
.iconPill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.iconPill::before { content: "\200b"; }

.pill.ok {
  background: color-mix(in oklab, var(--panel) 92%, transparent);
}

.pill.bad {
  background: color-mix(in oklab, var(--danger) var(--tint-fill), var(--panel));
}


.pill.armed {
  background: color-mix(in oklab, var(--ok) var(--tint-fill), var(--panel));
}

.pill.disarmed {
  background: color-mix(in oklab, var(--panel) 92%, transparent);
}

.statusBanner {
  container: banner / inline-size;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--gap-section);
  padding: 4px 14px;
  min-height: 44px;
  color: var(--fg);
  font-size: var(--fs-xl);
  font-weight: var(--fw-bold);
  text-transform: uppercase;
  letter-spacing: var(--tracking-caps);
  flex-shrink: 0;
  border-radius: var(--radius-container);
  background: color-mix(in oklab, var(--state-color, var(--info)) var(--tint-fill), var(--panel));
  transition: background 0.4s ease;
  /* the pulse's layer (::before, below) is placed in the banner and stays
     under its content */
  position: relative;
  isolation: isolate;
}
.statusBanner > .bannerContent,
.statusBanner > .bannerActions {
  position: relative;
  z-index: var(--z-raised);
}

.bannerContent {
  flex: 1;
  /* A flex item holding single-line text refuses to shrink below that text
     unless told to; without this a long banner set the content's minimum
     width and pushed the actions row (messages, Refresh, Home All, Abort)
     past the right edge (operator, 2026-09-12: "the messages button
     vanished briefly"). */
  min-width: 0;
  cursor: pointer;
  display: flex;
  align-items: center;
}

.bannerContent > span,
.bannerProgress > span:first-child {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* Re-parse banner: text + a progress track side by side (layout only —
   .progressTrack/.progressFill are the global program-progress styles).
   Track and fill are DIVs like GcodePanel's: as inline spans the fill
   ignored its width, so the track always read as an empty grey bar after
   the ellipsis (operator, 2026-09-12; the gateway always has an expected
   duration — a size estimate at worst — so the track is always shown).
   The text takes the slack and the track keeps ONE width at the right
   end, so it sits in the same place whatever the reason label or the
   elapsed readout does (operator: "does not appear in the same place"). */
.bannerProgress {
  display: inline-flex;
  align-items: center;
  gap: var(--gap-controls);
  width: 100%;
}
.bannerProgress > span:first-child {
  flex: 1;
  min-width: 0;
}
.bannerProgress > .progressTrack {
  flex: 0 0 160px;
}
/* The banner's two tiers (design wave D1, UI-N23) are class names the
   code and the specs read (.bannerError: safety, machine, connection;
   .bannerWarn: program, preview, configuration); their colour is the text
   role beside them (.text-danger / .text-warn). */

/* The transient actions may shrink (the text first, then they); the
   Abort's slot never does and paints above whatever they need past their
   box — the Abort cannot be pushed or covered by its own banner. */
.bannerActions {
  flex: 0 1 auto;
  min-width: 0;
}
.messagesFace { display: grid; justify-items: center; }
.messagesFace > span { grid-area: 1 / 1; display: inline-flex; align-items: center; gap: var(--gap-tight); white-space: pre; font-variant-numeric: tabular-nums; }
.messagesWidest { visibility: hidden; }
/* in the middle of the letters, not of their line */
.messagesFace svg { position: relative; top: 1px; }
/* A banner with little room: the letter and the number alone. */
@container banner (max-width: 700px) {
  .messagesWord { display: none; }
}
.bannerAbortSlot {
  flex: 0 0 auto;
  display: flex;
  position: relative;
  z-index: var(--z-raised);
  /* ONE edge that holds 3 : 1 on every banner background — each state
     tint, both phases of the pulse and the flash, every theme (Codex
     R525; contrast.spec): the danger button's own edge reaches 1.2–2.6
     there and --control-edge 1.5–2.8; --fg (the slider thumbs' identifier
     role) ≥ 6.2. A ring outside the button's border: no geometry. */
  border-radius: var(--radius-xl);
  box-shadow: 0 0 0 1px var(--fg);
}

.bannerContent > span { animation: banner-words 0.3s ease; }
@keyframes banner-words { from { opacity: 0; } }

/* The pulse moves the BACKGROUND — never the text (design wave D8,
   UI-D07): it faded the whole banner to 50 %, the state words included.
   The faint pole is the banner's own fill, the strong pole a layer under
   the content whose OPACITY pulses: the compositor runs it, nothing is
   painted per frame (F16 — the background animation painted the banner at
   60 Hz, about eight raster tiles each frame, on every idle machine). The
   layer takes no press (the banner's actions stay its own). */
.statusBanner.banner-pulse {
  background: color-mix(in oklab, var(--state-color, var(--info)) var(--tint-faint), var(--panel));
}
.statusBanner.banner-pulse::before {
  content: "";
  position: absolute;
  inset: 0;
  z-index: var(--z-base);
  border-radius: inherit;
  background: color-mix(in oklab, var(--state-color, var(--info)) var(--tint-fill), var(--panel));
  pointer-events: none;
  animation: banner-pulse var(--pulse-duration) ease-in-out infinite;
}
@keyframes banner-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0; }
}

.statusBanner.banner-flash {
  animation: flash-danger var(--flash-duration) step-start infinite;
}

@keyframes flash-danger {
  0%, 100% { background: color-mix(in oklab, var(--state-color) var(--tint-heavy), var(--panel)); }
  50% { background: var(--panel); }
}

/* Motion is optional (D8): no pulse, no flash — the state stays the
   static fill (the flash's "on" colour). */
@media (prefers-reduced-motion: reduce) {
  .statusBanner.banner-pulse::before,
  .statusBanner.banner-flash { animation: none; }
  .statusBanner.banner-flash { background: color-mix(in oklab, var(--state-color) var(--tint-heavy), var(--panel)); }
  .bannerContent > span { animation: none; }
}
/* Forced colours drop every background: the banner keeps an outline so
   the state line still reads as one (its words carry the state). */
@media (forced-colors: active) {
  .statusBanner { border: 2px solid CanvasText; }
}

/* ---- Macro param dialog ---- */
.macroPreview {
  display: block;
  margin-top: var(--gap-section);
  font-size: var(--fs-sm);
  color: var(--fg-muted);
}


/* ---- Stats dialog ----
   (.statsGrid/.donut/.legendDot etc. are global — see style.css and
    StatsDonut.vue) */



/* ─── MDI tab ─── */
.mdiTab {
  flex: 1;
  min-height: 0;
}

.mdiRow {
  display: flex;
  gap: var(--gap-controls);
  align-items: stretch;
}

.mdiInput {
  flex: 1;
  min-width: 0;
}

.mdiHistoryHeader {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.mdiHistoryList {
  min-height: 0;
}

.mdiHistoryList .codeLine {
  cursor: pointer;
}

.mdiHistoryEmpty { padding: var(--gap-section); }

.toolsTab {
  flex: 1;
  min-height: 0;
}
.toolsHead { padding-top: var(--gap-tight); }
.toolInSpindle { font-weight: var(--fw-semibold); }
.toolInSpindleDesc {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.probeState { margin-inline-start: auto; flex-shrink: 0; }




/* ── Portrait layout ─────────────────────────────────────────── */
@media (orientation: portrait) {
  .wrap {
    display: grid;
    grid-template-columns: var(--strip-fixed-w) 1fr;
    grid-template-rows: auto auto 1fr;
  }

  /* Header + status banner span both columns */
  .wrap > header.hdr {
    grid-column: 1 / -1;
    grid-row: 1;
  }
  .statusBanner {
    grid-column: 1 / -1;
    grid-row: 2;
  }

  /* Action strip: left column, vertical */
  .wrap > .strip {
    grid-column: 1;
    grid-row: 3;
    height: auto;
    width: var(--strip-fixed-w);
    flex-direction: column;
    overflow-x: hidden;
    /* Portrait scrolls vertically: the vertical band is ALWAYS present so
       hiding sections (keypad open) never widens the inner column and
       re-flows every control in it (the root box stayed 280 px — only the
       INNER width moved, which a bounding-box compare cannot see, UI-08).
       `overflow-y: scroll`, not `scrollbar-gutter: stable`: chosen while
       the strip was a <fieldset> (the outer Gate, gone since button gates
       package C), whose anonymous inner scroll box Chromium reserved no
       gutter in — the sticky Safety section measured 252 → 262 px when the
       overflow vanished (layout gate, 2026-09-20). It holds on the div too;
       same rule as landscape's `overflow-x: scroll`. */
    overflow-y: scroll;
    /* scroll axis is vertical here: top padding moves into the sticky
       SafetyStrip, left padding is restored (no horizontal scroll) */
    padding: 0 var(--gap-controls) var(--gap-controls) var(--gap-controls);
  }
  .wrap > .strip > * + * {
    border-left: none;
    padding-left: 0;
    border-top: 1px solid var(--border-subtle);
    padding-top: var(--gap-controls);
  }
  /* Vertical scroller: fade moves to the bottom edge */
  .wrap > .strip > .stripFade {
    right: auto;
    bottom: 0;
    border-top: none;
    padding-top: 0;
    margin-left: 0;   /* the landscape gap cancel (S1) is horizontal only */
  }
  .wrap > .strip > .stripFade::before {
    top: auto;
    right: 0;
    left: 0;
    /* Same content-box constraint as landscape, bottom padding here */
    bottom: calc(-1 * var(--gap-controls));
    width: auto;
    height: calc(2 * var(--gap-panel) + var(--gap-controls));
    -webkit-mask-image: linear-gradient(to bottom,
      transparent 0%, rgba(0, 0, 0, 0.15) 40%, rgba(0, 0, 0, 0.45) 70%,
      rgba(0, 0, 0, 0.8) 88%, black 100%);
    mask-image: linear-gradient(to bottom,
      transparent 0%, rgba(0, 0, 0, 0.15) 40%, rgba(0, 0, 0, 0.45) 70%,
      rgba(0, 0, 0, 0.8) 88%, black 100%);
  }

  /* Content: right column, viewer on top / side panel below. The viewer
     and the macro bar are ONE flex item: the bar takes its row out of the
     viewer, and the side pane sees the same column with or without macros
     (package 5, stage A — the viewer floor counts the bar) */
  .wrap > .content {
    grid-column: 2;
    grid-row: 3;
    flex-direction: column;
  }
  .viewerColumn {
    flex: 1 1 0;
    min-width: 0;
    min-height: var(--viewer-min-h-portrait);
  }
  .viewerPane {
    flex: 1 1 0;
  }
  .sidePane {
    flex: 1 1 0;
    width: auto;
    min-width: 0;
  }
}

</style>
