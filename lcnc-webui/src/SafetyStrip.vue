<script setup lang="ts">
// The three safety keys. They take nothing from App but their events' handlers
// (no prop, isolation 2026-12-26): what they show and do comes from the store
// (machineState.ts) and the gates. The machine info is the `info` slot's own part.
import { computed, inject, ref, type Ref } from "vue";
import Gate from "./Gate.vue";
import MachineBtn from "./MachineBtn.vue";
import { displayBeat } from "./displayGuard";
import { Lock, LockOpen, TriangleAlert, Power } from "lucide-vue-next";
import { usePermissions, usePermissionReasons } from "./permissions";
// the machine's state from the store itself, never through App (machineState.ts)
import { estopResets, isEnabled, pressPowersOff, pressResets } from "./machineState";
import { pressAnchor, pressGap, usePressGestures } from "./pressGesture";
import { showBtnHint } from "./btnHint";
import { PRESS_OVER_GAP } from "./statusText";
import { statusCurrent, statusRun } from "./ws/statusStore";
import { armed } from "./lcncWs";

const emit = defineEmits<{
  (e: "arm", value: boolean): void;
  (e: "estop"): void;
  (e: "estopReset"): void;
  (e: "machineOn"): void;
  (e: "machineOff"): void;
}>();

// The recovery order (button gates BG-11): arming waits for the trip's
// acknowledgement (armEnable — disarming never waits), E-Stop Reset needs arm
// and the acknowledgement (estopReset). The backend judges both; the dimmed
// button says why.
const can = usePermissions();
const reasons = usePermissionReasons();
const busy = inject<Ref<boolean>>("busy", ref(false));

// ── The E-Stop acts on the PRESS (operator, machine day 2026-11-21, P1a) ──
// Chromium on the touch panel turns a long press into a long-press gesture
// and dispatches no click: the UI E-Stop did nothing on a long press (F12).
// Every other control acts on its release, however long the press
// (releaseClick.ts); the E-Stop alone fires at pointerdown — any pointer,
// any finger, a second finger while the first holds a jog included.
//
// Each press is its OWN gesture, kept per pointer (Codex R420 MT-I01): its
// action is decided at its press — "estop" when the button reads E-Stop, sent
// at once; "reset" when it reads Reset and no newer status says otherwise
// (`pressResets`) — and its click (a tap, a mouse) ends
// exactly that gesture. A press that stopped the machine never becomes a
// Reset, however late its click and whatever another pointer does meanwhile;
// a Reset needs a press that BEGAN on Reset; a new press of the same pointer
// replaces what its last one left (a cancelled stylus press included). While
// it reads E-Stop the button owns its press (`data-press-owned`); as Reset it
// is a release control like any other. A KEY's press is one too, kept per key
// (pressGesture.ts, Codex R808 MT-I288): pressed on E-Stop it stops, whatever
// the button reads when it is let go; its repeats do nothing. An assistive
// activation has no press: it acts on the state it finds.
const estopGestures = new Map<number, { action: "estop" | "reset"; seq: number; run: number }>();
let estopGestureSeq = 0;
const ESTOP_GESTURE_KEEP_MS = 2000;   // a gesture whose click never came (the panel's long press) is forgotten
function onEstopPointerDown(e: PointerEvent) {
  if (e.pointerType === "mouse" && e.button !== 0) return;
  const action = pressResets() ? "reset" : "estop";
  // a status gap between the press and its click ends the Reset (statusRun)
  const g = { action, seq: ++estopGestureSeq, run: statusRun() } as const;
  estopGestures.set(e.pointerId, g);
  const pid = e.pointerId;
  const end = (u: PointerEvent) => {
    if (u.pointerId !== pid) return;
    window.removeEventListener("pointerup", end, true);
    window.removeEventListener("pointercancel", end, true);
    // keep the gesture for its click; drop it once no click of it can come
    setTimeout(() => { if (estopGestures.get(pid) === g) estopGestures.delete(pid); }, ESTOP_GESTURE_KEEP_MS);
  };
  window.addEventListener("pointerup", end, true);
  window.addEventListener("pointercancel", end, true);
  if (action === "estop") emit("estop");
}
/** The gesture this click ends, taken out; undefined: no press began here. */
function takeEstopGesture(e: MouseEvent) {
  const pid = (e as PointerEvent).pointerId;
  // a click that names no pointer (a browser without PointerEvent clicks):
  // only when exactly one gesture is open can it be that one's
  const key = typeof pid === "number" ? pid : estopGestures.size === 1 ? [...estopGestures.keys()][0]! : undefined;
  const g = key !== undefined ? estopGestures.get(key) : undefined;
  if (g !== undefined) estopGestures.delete(key!);
  return g;
}
function onEstopClick(e: MouseEvent) {
  if (e.detail === 0) {                       // a keyboard or assistive activation
    const { action, whole } = estopKeys.take(e);
    if (action === "estop" || !pressResets()) emit("estop");
    else if (whole) emit("estopReset");
    else showBtnHint(pressAnchor(e), PRESS_OVER_GAP);
    return;
  }
  const g = takeEstopGesture(e);
  if (g === undefined) return;                // no press of this pointer began here: nothing
  if (g.action === "estop") return;           // acted at its press: its click is consumed
  const gap = pressGap(g.run === statusRun());
  if (gap) showBtnHint(pressAnchor(e), gap);
  else if (pressResets()) emit("estopReset");
}
/** The keys' presses on the button. */
const estopKeys = usePressGestures(() => (pressResets() ? "reset" : "estop"));

// ── A locked Reset never holds the E-Stop back (Codex R802 MT-I286) ──
// The lock (not armed, a trip not acknowledged) is the RESET's. While it
// shows, the button is `disabled` and its wrapper explains; where the newest
// status no longer says E-Stop the press is an E-Stop all the same, taken here
// before the wrapper sees it. With the E-Stop still confirmed nothing is taken
// and the wrapper says why.
const resetLocked = computed(() => estopResets.value && !can.value.estopReset);
const lockedStop = () => resetLocked.value && !pressResets();
const taken = (e: Event) => { e.stopPropagation(); e.preventDefault(); };
function onLockedPointerDown(e: PointerEvent) {
  if (lockedStop()) onEstopPointerDown(e);
}
function onLockedClick(e: MouseEvent) {
  if (!resetLocked.value) return;             // the button's own click
  if (e.detail === 0) { if (!pressResets()) { taken(e); emit("estop"); } return; }
  if (takeEstopGesture(e)) taken(e);          // it stopped at its press: no explanation after it
}
function onLockedKeydown(e: KeyboardEvent) {
  if ((e.key !== "Enter" && e.key !== " ") || !lockedStop()) return;
  taken(e);
  if (!e.repeat) emit("estop");
}

// Power: the class `safety` — and with an old status the arm alone, for Power
// off only (`pressPowersOff`; App's powerOff sends it past `safety`).
const powerOpen = computed(() => (statusCurrent.value ? can.value.safety : can.value.armed));
const powerReason = computed(() => (statusCurrent.value ? reasons.value.safety : reasons.value.armed));
const powerOffShown = computed(() => isEnabled.value || !statusCurrent.value);

// What the press began as, its click does: an "off" press never switches on.
const powerPress = usePressGestures(() => (pressPowersOff() ? "off" : "on"));
function onPowerClick(e: Event) {
  const { action, whole } = powerPress.take(e);
  if (action === "off") emit("machineOff");
  else if (pressGap(whole)) showBtnHint(pressAnchor(e), pressGap(whole)!);
  else if (!pressPowersOff()) emit("machineOn");
}

</script>

<template>
  <div class="safetyStrip stripSection stripFixed">
    <div class="sub">Safety</div>
    <div class="safetyBtns row-controls">
      <div class="btnGate">
        <!-- Gateway rejects arm while a safety trip is unacknowledged; mirror
             that here so the greyed button points at the recovery path
             (Acknowledge) instead of a rejected click. Disarm stays allowed.
             The label is the NEXT ACTION (Arm / Disarm), like E-Stop / Reset
             — the state stays visible in the variant, the header pill and
             the status rows (UX-10, operator decision 2026-09-21). -->
        <MachineBtn
          type="arm"
          :active="armed"
          :disabled="busy || (!armed && !can.armEnable)"
          :reason="!armed && !can.armEnable ? reasons.armEnable : undefined"
          @click="emit('arm', !armed)"
          class="safetyBtn"
          block
        >
          <component :is="armed ? LockOpen : Lock" :size="18" />
          <span class="btn-label-sm stable-width"><span :class="{ alt: armed }">Arm</span><span :class="{ alt: !armed }">Disarm</span></span>
        </MachineBtn>
      </div>

      <div class="btnGate" @pointerdown.capture="onLockedPointerDown" @click.capture="onLockedClick" @keydown.capture="onLockedKeydown">
        <MachineBtn
          type="estop"
          :flashing="estopResets"
          :disabled="resetLocked"
          :reason="resetLocked ? reasons.estopReset : undefined"
          :aria-label="estopResets ? 'Reset E-Stop' : undefined"
          :title="estopResets ? 'Reset E-Stop' : undefined"
          :data-press-owned="estopResets ? undefined : ''"
          @pointerdown="onEstopPointerDown"
          @click="onEstopClick"
          @keydown="estopKeys.onKeydown"
          @keyup="estopKeys.onKeyup"
          class="safetyBtn"
          block
        >
          <TriangleAlert :size="18" />
          <span class="btn-label-sm stable-width"><span :class="{ alt: estopResets }">E-Stop</span><span :class="{ alt: !estopResets }">Reset</span></span>
        </MachineBtn>
      </div>

      <Gate :open="powerOpen" :reason="powerReason" class="btnGate">
        <MachineBtn
          type="machineOn"
          :active="isEnabled && statusCurrent"
          @pointerdown="powerPress.onPointerdown"
          @keydown="powerPress.onKeydown"
          @keyup="powerPress.onKeyup"
          @click="onPowerClick"
          class="safetyBtn"
          block
        >
          <Power :size="18" />
          <span class="btn-label-sm stable-width"><span :class="{ alt: powerOffShown }">Power on</span><span :class="{ alt: !powerOffShown }">Power off</span></span>
        </MachineBtn>
      </Gate>
    </div>

    <slot name="info" />
    <!-- the last thing this template updates (displayGuard.ts) -->
    <span hidden data-display-part="safety" :data-display-beat="displayBeat"></span>
  </div>
</template>

<style scoped>


.safetyBtns {
  flex-shrink: 0;
}
.btnGate {
  flex: 1;
  display: flex;
  min-width: 0;
}
/* Deliberate stack-tight reimpl: this class lands on a MachineBtn root,
   where Btn.vue's scoped .b (display: inline-flex, higher specificity than
   a global utility class) would beat .stack-tight. */
/* audit-ok: utility class would lose to Btn.vue's scoped .b display */
.safetyBtn {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--gap-tight);
  flex: 1;
  /* Three buttons share the sticky section: the action words (POWER OFF,
     DISARM — UX-10) need the width the size's 12 px side padding took
     (89 px of content in an 83 px box, layout gate). Layout only. */
  padding-left: var(--gap-tight);
  padding-right: var(--gap-tight);
}
/* A dimmed safety button with a reason is wrapped in .btnTip (BG-16: Power
   in E-Stop explains with the safety Gate's reason, Arm during a trip): the
   wrapper takes .safetyBtn and only PLACES — its button keeps the stacked
   interior, so the dimmed footprint is the enabled one. Layout only. */
.safetyBtn.btnTip {
  flex-direction: row;
  align-items: stretch;
  padding-left: 0;
  padding-right: 0;
}
/* audit-ok: the wrapped button is Btn.vue's root — no utility class reaches it */
.safetyBtn.btnTip > :deep(button) {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--gap-tight);
  padding-left: var(--gap-tight);
  padding-right: var(--gap-tight);
}
/* Portrait: the 280 px column gives each button ~74 px — POWER OFF (78 px)
   wraps onto two lines instead of clipping; the row grows for all three
   (block buttons stretch), which the 150 % portrait budget test measures. */
@media (orientation: portrait) {
  .safetyBtn .btn-label-sm { white-space: normal; text-align: center; }
}
</style>
