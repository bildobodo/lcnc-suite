// The ctl acknowledgement only proves the mock SENT a frame. The app batches
// status on rAF and renders later. Wait for the owning page's actual rendered
// generation before ANY interaction or assertion, including negative ones.
import { expect, type Page } from './test';
import { ctl } from './ctl';

export interface PlanePublication { session: string; gen: number }
export async function sendPlanePublication(op: Record<string, unknown>): Promise<PlanePublication[]> {
  expect(op.op).toBe('status_delta');
  const result = await ctl(op);
  expect(result.ok).toBe(true);
  expect(Array.isArray(result.publications)).toBe(true);
  return result.publications;
}
export async function renderedPlanePublication(page: Page, sent: PlanePublication[], pausedClock = false): Promise<void> {
  const session = await page.evaluate(() => sessionStorage.getItem('lcnc-session-id'));
  const own = sent.filter(p => p.session === session);
  expect(own, 'one publication for this page connection').toHaveLength(1);
  expect(Number.isSafeInteger(own[0]!.gen)).toBe(true);
  // Later idle publications retain the scripted data and envelope. A later
  // unrelated page's counter never counts; the session is checked again.
  await expect.poll(async () => {
    // A publication injected DURING a paused-clock hold still needs a render
    // frame. Advance one frame per observation, not a real-time sleep or a
    // jump past the held action. The publication remains the exit condition.
    if (pausedClock) await page.clock.runFor(16);
    if (await page.evaluate(() => sessionStorage.getItem('lcnc-session-id')) !== session) return -1;
    const value = await page.locator('[data-plane-guide]').getAttribute('data-plane-publication');
    return value === null ? -1 : Number(value);
  }, { message: `Plane Setup rendered publication ${own[0]!.gen}` }).toBeGreaterThanOrEqual(own[0]!.gen);
}
export async function publishPlane(page: Page | Page[], op: Record<string, unknown>, pausedClock = false): Promise<void> {
  const sent = await sendPlanePublication(op);
  for (const p of Array.isArray(page) ? page : [page]) {
    await renderedPlanePublication(p, sent, pausedClock);
    await currentPlanePlan(p);
  }
}

/** Script a future response; this does NOT pretend it was already requested. */
type PlanCommand = 'twp_orient_plan' | 'twp_upright_plan';
const plans = new WeakMap<Page, Partial<Record<PlanCommand, Record<string, unknown> | 'silent'>>>();
export async function setPlanePlan(page: Page, reply: Record<string, unknown> | 'silent', cmd: PlanCommand = 'twp_orient_plan'): Promise<void> {
  await ctl({ op: 'replyFor', cmd, reply });
  plans.set(page, { ...plans.get(page), [cmd]: reply });
}
const planCommand = (key: unknown): PlanCommand => typeof key === 'string' && key.startsWith('upright:') ? 'twp_upright_plan' : 'twp_orient_plan';
export async function currentPlanePlan(page: Page): Promise<void> {
  const raw = await page.locator('[data-plane-guide]').getAttribute('data-plane-plan');
  const reply = plans.get(page)?.[planCommand(raw && JSON.parse(raw).key)];
  // A deliberate unanswered request is tested as such; never wait through its
  // timeout here. A view which does not need a plan has no current key.
  if (raw && JSON.parse(raw).key && reply !== undefined && reply !== 'silent') await renderedPlanePlan(page, reply);
}
export async function renderedPlanePlan(page: Page, expected?: Record<string, unknown> | 'silent'): Promise<void> {
  const raw = await page.locator('[data-plane-guide]').getAttribute('data-plane-plan');
  const reply = expected ?? plans.get(page)?.[planCommand(raw && JSON.parse(raw).key)];
  expect(reply, 'this page has a scripted plan response').toBeDefined();
  await expect.poll(async () => {
    const raw = await page.locator('[data-plane-guide]').getAttribute('data-plane-plan');
    if (raw === null) return null;
    const read = JSON.parse(raw);
    return reply === 'silent' ? { value: read.value } : { value: read.value, why: read.why };
  }, { message: 'the current head plan is rendered', timeout: 15_000 }).toEqual(reply === 'silent' ? { value: null }
    : reply!.ok === true ? { value: { target: reply!.target, from: reply!.from, retract: reply!.retract }, why: null }
      : { value: null, why: reply!.error });
}
/** For an intentionally stale plan reply, a following rendered status is an
 * ordered barrier: asserting the already closed button alone proves nothing. */
export async function publishPlaneReply(page: Page, frame: Record<string, unknown>): Promise<void> {
  await ctl({ op: 'raw', frame });
  await publishPlane(page, { op: 'status_delta', data: {} });
}
