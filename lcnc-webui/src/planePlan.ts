// A page request ticket, not a gateway plan. Old replies never fill the new
// picture. Every start sends the shown target to the gateway's fresh solve.
import { finite, object } from "./planeGuideStatus";
export interface PlanePlan { target: { b: number; c: number }; from: { b: number; c: number }; retract: boolean }
export interface PlanePlanRead { serial: number; key: string | null; value: PlanePlan | null; why: string | null; retryable: boolean }
export const newPlanePlanRead = (): PlanePlanRead => ({ serial: 0, key: null, value: null, why: 'Plane plan not read', retryable: false });
export function beginPlanePlan(previous: PlanePlanRead, key: string | null): PlanePlanRead {
  return { serial: previous.serial + 1, key, value: null, retryable: false,
    why: key === null ? 'Wait for the machine to stand still'
      : key === previous.key && previous.value === null ? previous.why : 'Reading head target' };
}
export function acceptPlanePlan(current: PlanePlanRead, ticket: PlanePlanRead, reply: unknown): PlanePlanRead {
  if (ticket.serial !== current.serial || ticket.key !== current.key || current.key === null) return current;
  const r = object(reply), target = object(r?.target), from = object(r?.from);
  const b = finite(target?.b), c = finite(target?.c), fb = finite(from?.b), fc = finite(from?.c);
  if (r?.ok !== true || b === null || c === null || fb === null || fc === null || typeof r.retract !== 'boolean') {
    return { ...current, value: null, retryable: true,
      why: typeof r?.error === 'string' ? r.error : 'Head target not read — try again' };
  }
  return { ...current, value: { target: { b, c }, from: { b: fb, c: fc }, retract: r.retract }, why: null, retryable: false };
}
