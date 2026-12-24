// A status as a test's page has it (status truth S2): received now on this
// connection, of this visible epoch, and — with `show` — adopted. Import after
// "./testGlobals".
import { handleStatusMessage, noteVisibility } from "./ws/statusStore";

let epoch = 0;
/** The page is visible: a new epoch, named by the statuses that follow. */
export function visiblePage(): void { noteVisibility(true); epoch = noteVisibility(false); }
/** A status received `age` ms ago; it waits for its frame. */
export function receiveStatus(data: Record<string, unknown>, age = 0): void {
  handleStatusMessage({ type: "status", data, vis_epoch: epoch }, performance.timeOrigin + performance.now() - age, 1);
}
