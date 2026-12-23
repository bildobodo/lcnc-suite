// MDI input + send-history navigation, extracted from App.vue.
//
// In-memory entries carry a monotonic id so the template's :key can stay
// stable across unshift/slice mutations. The persisted form (in
// loadMdiHistory / saveMdiHistory) is plain string[] so older sessions
// stay compatible.
//
// The arrow-key history navigation tracks two extra refs: an index into
// the history list (-1 = "live editing") and a saved snapshot of the
// in-progress text so ArrowUp restores the user's mid-typed command when
// they back out of the history entirely.

import { ref, onMounted, watch } from "vue";
import { loadMdiHistory, saveMdiHistory, settingsVersion } from "./defaults";
import type { WsCommand } from "./lcnc";

export interface MdiEntry { id: number; text: string }

const MDI_MAX_HISTORY = 50;

interface UseMdiHistoryOptions {
  /** Dispatch the MDI command through the caller's GATED path (App.vue's
   *  fire()). Named `fire`, not `send`, so the one-path-per-command rule is
   *  visible here: MDI starts machine motion and must carry the permission
   *  re-check and busy latch like every other `mdi` call site (issue #31). */
  fire: (cmd: WsCommand) => void;
  /** Runs after a send left the line: the caller hands focus back to the
   *  field through the guarded transition — the field's own send disables
   *  it for the busy latch, which drops the focus it held, and an unfocused
   *  document is where Space is Cycle Start (the number keypad's UI-I06
   *  class; review round 4 turned it up on the MDI line). */
  afterSend?: () => void;
  /** May the line be SENT now? The line itself is a free draft (button
   *  gates BG-05); a send the gate refuses keeps the text and writes no
   *  history — `refused` tells why at the line. Absent: always. */
  canSend?: () => boolean;
  refused?: () => void;
}

export function useMdiHistory(opts: UseMdiHistoryOptions) {
  const mdiText = ref("");
  const mdiHistory = ref<MdiEntry[]>([]);
  const mdiHistoryIndex = ref(-1);
  const mdiSavedInput = ref("");
  let _mdiNextId = 0;

  // Hydrate from the server-synced store. Does not block setup; the list
  // appears empty for the first paint and fills on the next tick.
  onMounted(() => {
    mdiHistory.value = loadMdiHistory().map(text => ({ id: _mdiNextId++, text }));
  });

  // The list is the server's (package 5a): another client's lines appear here.
  // While the operator pages, the line keeps its text and paging starts at
  // the top again — no search for the old place by its text.
  watch(settingsVersion, () => {
    const texts = loadMdiHistory();
    if (texts.length === mdiHistory.value.length && texts.every((t, i) => t === mdiHistory.value[i]!.text)) return;
    mdiHistory.value = texts.map(text => ({ id: _mdiNextId++, text }));
    mdiHistoryIndex.value = -1;
  });

  function persistMdiHistory() {
    saveMdiHistory(mdiHistory.value.map(e => e.text));
  }

  function handleMdiSend() {
    const cmd = mdiText.value.trim();
    if (!cmd) return;
    if (opts.canSend && !opts.canSend()) { opts.refused?.(); return; }
    if (mdiHistory.value[0]?.text !== cmd) {
      mdiHistory.value.unshift({ id: _mdiNextId++, text: cmd });
      if (mdiHistory.value.length > MDI_MAX_HISTORY) {
        mdiHistory.value = mdiHistory.value.slice(0, MDI_MAX_HISTORY);
      }
    }
    persistMdiHistory();
    mdiHistoryIndex.value = -1;
    mdiSavedInput.value = "";
    opts.fire({ cmd: "mdi", text: cmd });
    mdiText.value = "";
    opts.afterSend?.();
  }

  function clearMdiHistory() {
    mdiHistory.value = [];
    persistMdiHistory();
    mdiHistoryIndex.value = -1;
    mdiSavedInput.value = "";
  }

  function onMdiKeydown(e: KeyboardEvent) {
    // Send on KEYDOWN, not keyup: an Enter keydown on a focused on-screen
    // key (the keyboard's X) activates that key, and after the guarded
    // focus return its keyup would land here — a keyup handler sent the
    // draft the operator was only closing the helper on (review round 4,
    // UI-I10). Auto-repeat and an IME's committing Enter never send.
    if (e.key === "Enter") {
      if (e.repeat || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      handleMdiSend();
      return;
    }
    if (e.key === "ArrowDown") {
      e.preventDefault();
      e.stopPropagation();
      if (mdiHistory.value.length === 0) return;
      if (mdiHistoryIndex.value === -1) {
        mdiSavedInput.value = mdiText.value;
      }
      if (mdiHistoryIndex.value < mdiHistory.value.length - 1) {
        mdiHistoryIndex.value++;
        mdiText.value = mdiHistory.value[mdiHistoryIndex.value]?.text ?? "";
      }
      return;
    }
    if (e.key === "ArrowUp") {
      e.preventDefault();
      e.stopPropagation();
      if (mdiHistoryIndex.value < 0) return;
      mdiHistoryIndex.value--;
      if (mdiHistoryIndex.value === -1) {
        mdiText.value = mdiSavedInput.value;
      } else {
        mdiText.value = mdiHistory.value[mdiHistoryIndex.value]?.text ?? "";
      }
      return;
    }
  }

  return {
    mdiText,
    mdiHistory,
    mdiHistoryIndex,
    handleMdiSend,
    clearMdiHistory,
    onMdiKeydown,
  };
}
