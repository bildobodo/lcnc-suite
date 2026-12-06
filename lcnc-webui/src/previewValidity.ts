// M1 (machine day 2026-12-05; Codex R585 MT-I95, R586): is the publication
// ON SCREEN current for the active load? Not while its last parse attempt
// failed (`preview_failed`), and not while it is the publication an attempt
// failed to replace (`preview_invalid`) — the latter outlives the attempt
// lock: a Reparse or a changed input allows a new attempt, only a new
// publication, a verify-same or an unload make the shown one current again.
// ONE rule for the drawn path, the collision check, the simulation and the
// start's page check.
import { computed } from "vue";
import { activeProgramId, previewFailed, previewInvalid, viewerGcode } from "./lcncWs";

/** True: what the view shows of the active load is not current (M1). */
export const shownPreviewInvalid = computed<boolean>(() => {
  const active = activeProgramId.value;
  if (!active) return false;
  if (previewFailed.value?.programId === active) return true;
  const inv = previewInvalid.value;
  return !!inv && inv.programId === active && viewerGcode.value?.publishedVersion === inv.version;
});
