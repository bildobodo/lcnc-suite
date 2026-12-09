// The page's one-time migration of settings a browser kept in localStorage
// from before the server held them (main.ts bootstrap, before the app
// mounts): `lcnc-defaults` (every server section), the legacy
// `lcnc-probe-params` and `lcnc-toolsetter-params`.
//
// Two rules (M8 device list, Codex R624–R626):
//  - A section is ADOPTED — set in the bootstrap's server settings, which
//    initServerDefaults takes as the server's confirmed state — only once the
//    server TOOK it. A refusal or a failure confirms nothing: the value stays
//    in localStorage for a later try (a protected section needs a connection,
//    BG-14 — the bootstrap has none, so it never acts from here, BG-19).
//  - A device WITHOUT a profile (unsaved — M8: the gateway makes no profile
//    on its own — or without a token) migrates no device section and keeps
//    its local values. Decided BEFORE "the server has it already": the
//    template's view answers every device section with `{}` (R626), and the
//    clean-up of a stale local copy would drop them. Once the device is saved,
//    its profile holds every device section, so the next load uploads nothing
//    into it (R625: `{}` is a server value) and drops the local copy.
import { DEVICE_SECTIONS } from "./defaults";

export interface MigrationDeps {
  /** The section's save (PUT /settings/{section}): true once the server took it. */
  save(section: string, data: unknown): Promise<boolean>;
  storage: Pick<Storage, "getItem" | "setItem" | "removeItem">;
}

const DEFAULTS_KEY = "lcnc-defaults";
const PROBE_KEY = "lcnc-probe-params";
const TOOLSETTER_KEY = "lcnc-toolsetter-params";

/** Run the three migrations. `serverSettings` (the bootstrap's GET
 *  /settings) gains each section the server took; `hasProfile`: the answer
 *  named this device's profile. Never throws: a migration that fails is
 *  said on the console and left for the next load. */
export async function migrateLocalSettings(serverSettings: Record<string, unknown>, hasProfile: boolean,
                                           serverSections: readonly string[], deps: MigrationDeps): Promise<void> {
  const { save, storage } = deps;
  try {
    const raw = storage.getItem(DEFAULTS_KEY);
    if (raw) {
      const local = JSON.parse(raw) as Record<string, unknown>;
      /** Server sections that stay local: refused, failed, or a device
       *  section of a device without a profile. */
      const kept = new Set<string>();
      await Promise.all(serverSections.map(async (key) => {
        if (!local[key]) return;
        if (!hasProfile && DEVICE_SECTIONS.has(key)) { kept.add(key); return; }
        if (serverSettings[key]) return;     // the server has it: the local copy is stale
        if (await save(key, local[key])) serverSettings[key] = local[key];
        else kept.add(key);
      }));
      // Rewrite localStorage keeping local-only sections AND every server
      // section that stays local (so it isn't lost and retries next boot).
      const remaining: Record<string, unknown> = {};
      for (const [k, v] of Object.entries(local)) {
        if (!serverSections.includes(k) || kept.has(k)) remaining[k] = v;
      }
      storage.setItem(DEFAULTS_KEY, JSON.stringify(remaining));
    }
  } catch (e) {
    console.warn("[migrate] lcnc-defaults migration failed", e);
  }

  // legacy lcnc-probe-params → the server's "probe" section
  try {
    const probeRaw = storage.getItem(PROBE_KEY);
    if (probeRaw && !serverSettings.probe) {
      const probeLocal = JSON.parse(probeRaw) as Record<string, unknown>;
      if (await save("probe", probeLocal)) {
        serverSettings.probe = probeLocal;
        storage.removeItem(PROBE_KEY);
      }
    } else if (probeRaw) {
      storage.removeItem(PROBE_KEY); // server already has it — local copy stale
    }
  } catch (e) {
    console.warn("[migrate] lcnc-probe-params migration failed", e);
  }

  // legacy lcnc-toolsetter-params → the server's "toolsetter" section
  try {
    const tsRaw = storage.getItem(TOOLSETTER_KEY);
    if (tsRaw && !serverSettings.toolsetter) {
      const tsLocal = JSON.parse(tsRaw) as Record<string, unknown>;
      delete tsLocal.toolNumber; // toolNumber lives in App.vue
      if (await save("toolsetter", tsLocal)) {
        serverSettings.toolsetter = tsLocal;
        storage.removeItem(TOOLSETTER_KEY);
      }
    } else if (tsRaw) {
      storage.removeItem(TOOLSETTER_KEY); // server already has it — local copy stale
    }
  } catch (e) {
    console.warn("[migrate] lcnc-toolsetter-params migration failed", e);
  }
}
