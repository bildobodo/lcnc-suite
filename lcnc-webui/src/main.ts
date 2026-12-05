import { createApp } from 'vue'
import './style.css'
import App from './App.vue'
import { fetchSettings, saveSettingsSection } from './lcncApi'
import { initServerDefaults } from './defaults'
import { deviceToken, initDeviceToken } from './deviceToken'
import { initDragScroll } from './dragScroll'
import { initScrollFade } from './scrollFade'
import { initTouchDetect } from './touchDetect'
import { initFocusModality } from './focusModality'
import { installReleaseClick } from './releaseClick'
import { initFlashClock } from './flashClock'
import { startClientDiag } from './clientDiag'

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

  // Strip a localStorage key for one server section only AFTER its save lands.
  // A failed save keeps the data locally so the next boot retries it, instead
  // of wiping it from both places (the old code stripped before awaiting).
  async function migrateSection(section: string, data: any): Promise<boolean> {
    try {
      await saveSettingsSection(section, data, serverRevs[section] ?? 0);
      return true;
    } catch (e) {
      console.warn(`[migrate] ${section} save failed — kept in localStorage for retry`, e);
      return false;
    }
  }

  // One-time migration: lcnc-defaults localStorage → server for server sections
  // Only run if REST fetch succeeded (otherwise we'd migrate stale data)
  if (fetchOk) try {
    const raw = localStorage.getItem("lcnc-defaults");
    if (raw) {
      const local = JSON.parse(raw);
      const failed = new Set<string>();
      await Promise.all(SERVER_SECTIONS.map(async (key) => {
        if (local[key] && !serverSettings[key]) {
          serverSettings[key] = local[key];
          if (!(await migrateSection(key, local[key]))) failed.add(key);
        }
      }));
      // Rewrite localStorage keeping local-only sections AND any server section
      // whose migration failed (so it isn't lost and retries next boot).
      const remaining: Record<string, any> = {};
      for (const [k, v] of Object.entries(local as Record<string, any>)) {
        if (!SERVER_SECTIONS.includes(k) || failed.has(k)) remaining[k] = v;
      }
      localStorage.setItem("lcnc-defaults", JSON.stringify(remaining));
    }
  } catch (e) {
    console.warn("[migrate] lcnc-defaults migration failed", e);
  }

  // One-time migration: legacy lcnc-probe-params → server "probe" section
  if (fetchOk) try {
    const probeRaw = localStorage.getItem("lcnc-probe-params");
    if (probeRaw && !serverSettings.probe) {
      const probeLocal = JSON.parse(probeRaw);
      serverSettings.probe = probeLocal;
      if (await migrateSection("probe", probeLocal)) localStorage.removeItem("lcnc-probe-params");
    } else if (probeRaw) {
      localStorage.removeItem("lcnc-probe-params"); // server already has it — local copy stale
    }
  } catch (e) {
    console.warn("[migrate] lcnc-probe-params migration failed", e);
  }

  // One-time migration: legacy lcnc-toolsetter-params → server "toolsetter" section
  if (fetchOk) try {
    const tsRaw = localStorage.getItem("lcnc-toolsetter-params");
    if (tsRaw && !serverSettings.toolsetter) {
      const tsLocal = JSON.parse(tsRaw);
      delete tsLocal.toolNumber; // toolNumber lives in App.vue
      serverSettings.toolsetter = tsLocal;
      if (await migrateSection("toolsetter", tsLocal)) localStorage.removeItem("lcnc-toolsetter-params");
    } else if (tsRaw) {
      localStorage.removeItem("lcnc-toolsetter-params"); // server already has it — local copy stale
    }
  } catch (e) {
    console.warn("[migrate] lcnc-toolsetter-params migration failed", e);
  }

  initServerDefaults(serverSettings, fetchOk, serverRevs, serverDevice);
  createApp(App).mount('#app');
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
