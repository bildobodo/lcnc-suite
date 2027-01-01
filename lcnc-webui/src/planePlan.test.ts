import { describe, expect, it } from 'vitest';
import { acceptPlanePlan, beginPlanePlan, newPlanePlanRead } from './planePlan';
const answer = { ok: true, target: { b: -28.4, c: 100.2 }, from: { b: 0, c: 0 }, retract: true };
describe('only the current request may supply the shown path', () => {
  it('closes immediately on a move; ignores the delayed old answer', () => {
    const first = beginPlanePlan(newPlanePlanRead(), 'first');
    const moving = beginPlanePlan(first, null);
    expect(acceptPlanePlan(moving, first, answer)).toBe(moving);
    const next = beginPlanePlan(moving, 'after-jog');
    expect(acceptPlanePlan(next, first, answer)).toBe(next);
    expect(acceptPlanePlan(next, next, answer).value).toEqual({ target: answer.target, from: answer.from, retract: true });
  });
  it('returning to the same numbers does not revive an earlier reply', () => {
    const first = beginPlanePlan(newPlanePlanRead(), 'same');
    const second = beginPlanePlan(beginPlanePlan(first, 'away'), 'same');
    expect(acceptPlanePlan(second, first, answer)).toBe(second);
  });
  it.each([null, {}, { ...answer, target: { b: null, c: 0 } }, { ...answer, from: null }, { ...answer, retract: undefined }])('unread fields stay closed: %j', reply => {
    const now = beginPlanePlan(newPlanePlanRead(), 'asked'); expect(acceptPlanePlan(now, now, reply).value).toBeNull();
  });
  it('keeps the exact gateway reason and no old target', () => {
    const now = beginPlanePlan(newPlanePlanRead(), 'asked');
    expect(acceptPlanePlan(now, now, { ok: false, error: 'Machine moving' })).toMatchObject({ value: null, why: 'Machine moving' });
  });
});
