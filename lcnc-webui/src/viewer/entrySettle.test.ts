import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { EntrySettle } from "./entrySettle";

const A = [0, 0, 0], B = [5, 0, 0];
let told = 0, s: EntrySettle;
beforeEach(() => { vi.useFakeTimers(); told = 0; s = new EntrySettle(0.05, 500, () => { told++; }); });
afterEach(() => { vi.useRealTimers(); });
/** One status every `every` ms with this pose, for `ms`. */
const stand = (jp: unknown, ms: number, every = 10) => { for (let t = 0; t < ms; t += every) { s.note(A, jp); vi.advanceTimersByTime(every); } };

it("tells once the pose was held, statuses of it included", () => {
  stand(B, 490); expect(told).toBe(0);
  stand(B, 10); expect(told).toBe(1);
});
it("a move goes on waiting; noise does not", () => {
  for (let x = 1; x < 20; x++) stand([x, 0, 0], 100);
  expect(told).toBe(0);
  stand([19.01, 0, 0], 410);
  expect(told).toBe(1);
});
it("back at the base pose and away again: a whole wait of its own", () => {
  stand(B, 300); stand(A, 190); stand(B, 490);
  expect(told).toBe(0);
  stand(B, 10); expect(told).toBe(1);
});
it("stays at the base pose: nothing to tell; an unread pose changes nothing", () => {
  stand(B, 100); stand(A, 2000); expect(told).toBe(0);
  stand(B, 100); stand(undefined, 400); expect(told).toBe(1);
});
