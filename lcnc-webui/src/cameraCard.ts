// The camera card of THIS tab (operator 2026-12-08): its place, its size and
// whether it is open belong to the tab. The tab reads them from its device's
// stored camera section ONCE per page load — when the server's settings are
// first there — and never follows a later change from elsewhere: another tab
// of the same device, a reconnect (a new settings_init), a remount of the card
// (the camera function switched off and on). The cross-tab follow was never
// wanted, only "never off-screen" (CameraPip clamps what it shows into the
// viewer, whatever is stored).
//
// Every change the tab makes stores the tab's WHOLE card state — the open
// state and the layout together, the overlay fields as the server holds them
// — so the next page load starts where this tab left it. A save refused as
// stale (another tab of the device saved in the same moment) is not retried:
// the other tab's state is the stored one then, and this tab keeps showing
// its own (decisions 2026-12-08).
//
// The one exception is the tab's OWN "Reset This Device": its own action, so
// the card takes the stored state again — once the reset's new camera
// revision is there (the reset's reply carries none; the new state comes as a
// settings change, before or after the reply). A NEWER action of the tab on
// its card ends that pending take: a drag or resize at its START, Show / Hide
// / Close at the action — the operator closed Settings and used the card
// before the reset's state came (Codex R611 MT-I100: the late state closed a
// card under a held resize and replaced a finished change). No take lands
// while a gesture is under way.
//
// Module state, not component state: CameraPip mounts and unmounts with the
// camera function, ThreeViewer owns the Show/Hide toggle — both read these.
import { ref, watch } from "vue";
import { loadCameraDefaults, saveCameraDefaults, sectionServerRev, serverSettingsReady, settingsVersion } from "./defaults";

const start = loadCameraDefaults();
/** Open in this tab. */
export const pipVisible = ref(start.pipVisible);
/** The card's place in the viewer (−1: automatic, bottom right) and its
 *  content size — the stored values; what is SHOWN is clamped by CameraPip. */
export const pipX = ref(start.pipX);
export const pipY = ref(start.pipY);
export const pipW = ref(start.pipWidth);
export const pipH = ref(start.pipHeight);

/** The stored state was taken in this page load, or the tab changed its card
 *  before the server's settings came: what the tab shows is its own. */
let taken = false;
/** "Reset This Device" sent from this tab: the camera revision before it,
 *  and whether the gateway confirmed it. */
let reset: { from: number; ok: boolean } | null = null;
/** A drag or resize of the card is under way. */
let gesture = false;

function takeStored(): void {
  const c = loadCameraDefaults();
  pipVisible.value = c.pipVisible;
  pipX.value = c.pipX;
  pipY.value = c.pipY;
  pipW.value = c.pipWidth;
  pipH.value = c.pipHeight;
}

/** Once per page load: the stored state, once the server's settings are
 *  there (a failed bootstrap fetch: when the connection brings them). */
function takeOnce(): void {
  if (taken || !serverSettingsReady.value) return;
  taken = true;
  takeStored();
}

watch(serverSettingsReady, takeOnce);
takeOnce();

/** A drag or resize of the card begins: a newer own action — a reset whose
 *  state has not come yet takes nothing (R611 MT-I100). */
export function cardGestureStarted(): void {
  gesture = true;
  taken = true;
  reset = null;
}

/** The gesture's owner is gone (the card unmounted under it — focus lost,
 *  then the camera function switched off before the release; Codex R613
 *  MT-I101): the lock ends with it. Nothing is stored — a function switched
 *  off is no change of the card; the tab keeps what it showed. Like every end
 *  of a gesture it is the newer action: a reset held back under a gesture
 *  that began before it is dropped, never left to land on a later bump. */
export function cardGestureEnded(): void {
  gesture = false;
  reset = null;
}

/** The tab changed its card (a drag or resize ended, Show / Hide / Close): it
 *  is the tab's own from now on, a pending reset take ends, and its whole
 *  state is stored for the next page load. */
export function storeCard(): void {
  gesture = false;
  taken = true;
  reset = null;
  saveCameraDefaults({
    ...loadCameraDefaults(),
    pipVisible: pipVisible.value,
    pipX: pipX.value,
    pipY: pipY.value,
    pipWidth: pipW.value,
    pipHeight: pipH.value,
  });
}

/** This tab is about to reset its own device: the camera revision now. */
export function ownResetSent(): void {
  reset = { from: sectionServerRev("camera"), ok: false };
}

/** The own reset's reply: refused — nothing to take; done — the stored state
 *  is taken once the camera revision is past the one before the reset. */
export function ownResetDone(ok: boolean): void {
  if (!reset) return;
  if (!ok) { reset = null; return; }
  reset.ok = true;
  takeAfterReset();
}

function takeAfterReset(): void {
  if (!reset?.ok || gesture || !serverSettingsReady.value || sectionServerRev("camera") <= reset.from) return;
  reset = null;
  takeStored();
}

watch(settingsVersion, takeAfterReset);

/** Tests: a fresh page load. */
export function resetCameraCardForTests(): void {
  taken = false;
  reset = null;
  gesture = false;
  const c = loadCameraDefaults();
  pipVisible.value = c.pipVisible;
  pipX.value = c.pipX;
  pipY.value = c.pipY;
  pipW.value = c.pipWidth;
  pipH.value = c.pipHeight;
}
