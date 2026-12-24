import { createApp } from 'vue'
import './style.css'
import App from './App.vue'
import { fetchSettings, saveSettingsSection } from './lcncApi'
import { initServerDefaults } from './defaults'
import { migrateLocalSettings } from './settingsMigration'
import { deviceToken, initDeviceToken } from './deviceToken'
import { initDragScroll } from './dragScroll'
import { initScrollFade } from './scrollFade'
import { initTouchDetect } from './touchDetect'
import { initFocusModality } from './focusModality'
import { installReleaseClick } from './releaseClick'
import { initFlashClock } from './flashClock'
import { startClientDiag } from './clientDiag'
import { reportVueErrors, startDisplayGuard } from './displayGuard'
import { startStatusWatch } from './statusWatch'

const SERVER_SECTIONS = ["macros", "machine", "camera", "mdi", "gamepad", "keyboard", "probe", "toolsetter", "display", "viewer", "panels", "macroBar", "simulation", "features", "probeCalibration"];

async function bootstrap() {
  initTouchDetect();
  // The focus ring only after a keyboard navigation (M3, focusModality.ts).
  initFocusModality();
  // A long press acts on its release (machine day F12, P1a): the panel's
  // browser dispatches no click after a long-press gesture.
  installReleaseClick();
  initFlashClock();
  // This browser's device token BEFORE the first settings fetch: the
  // gateway answers with this device's own settings (settings split).
  initDeviceToken();

  let serverSettings: Record<string, any> = {};
  let serverRevs: Record<string, number> = {};
  let serverDevice: unknown = undefined;
  let fetchOk = false;
  try {
    const asked = deviceToken();
    ({ settings: serverSettings, revs: serverRevs, device: serverDevice } = await fetchSettings());
    // Another tab's first start may have stored ITS token meanwhile (R336):
    // an answer for the token this page no longer holds is not its settings
    // — the connection's own settings_init brings them (Codex R338 SS-I02).
    fetchOk = deviceToken() === asked;
    if (!fetchOk) serverSettings = {};
  } catch (e) {
    console.error("[settings] initial fetch failed; deferring to WS settings_init:", e);
  }

  // The one-time migration of settings kept in localStorage
  // (settingsMigration.ts). A section is adopted only once its save landed;
  // a failed save keeps the data locally so the next boot retries it. A
  // device without a profile (M8: unsaved, or no token) migrates no device
  // section and keeps its local values. Only if the REST fetch succeeded
  // (otherwise we'd migrate stale data).
  async function migrateSection(section: string, data: unknown): Promise<boolean> {
    try {
      await saveSettingsSection(section, data, serverRevs[section] ?? 0);
      return true;
    } catch (e) {
      console.warn(`[migrate] ${section} save failed — kept in localStorage for retry`, e);
      return false;
    }
  }
  let storage: Storage | null = null;
  try { storage = localStorage; } catch { /* the browser blocks its storage: nothing to migrate */ }
  if (fetchOk && storage) {
    const hasProfile = typeof (serverDevice as { id?: unknown } | undefined)?.id === "string";
    await migrateLocalSettings(serverSettings, hasProfile, SERVER_SECTIONS, { save: migrateSection, storage });
  }

  initServerDefaults(serverSettings, fetchOk, serverRevs, serverDevice);
  const app = createApp(App);
  reportVueErrors(app);
  app.mount('#app');
  startDisplayGuard();
  startStatusWatch();   // the age of the shown status
  initDragScroll();
  initScrollFade();
  startClientDiag();

  // The DEV-only "UNGATED" outline (every control without a <Gate>
  // ancestor) leaned on the outer armed fieldset and is gone with it
  // (button gates package C): the static control inventory
  // (controlScan.ts + controlInventory.test.ts) now proves every control a
  // disarmed client can operate, and what it does.
}

bootstrap();
