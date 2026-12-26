import type { useRouter } from 'expo-router';
import { PlanDay } from '@/state/types';

/** What a tap on a day in Plan's week list opens: a run's page, once done its activity page (what she actually ran, as
 * Today opens), or a strength day's page. */
export type DayTap = { kind: 'run' | 'activity' | 'strength'; id: string };

/**
 * A tap on a day opens, in this order: a run she added that isn't done yet, a past strength day she can still mark
 * done, a done run outside the plan shown on a rest day, the day's plan run, else its strength day. A plain rest day
 * opens nothing (null).
 */
export function dayTap(day: PlanDay | undefined): DayTap | null {
  if (!day) return null;
  if (day.addedRunId) return { kind: 'run', id: day.addedRunId };
  if (day.strength?.canMarkDone) return { kind: 'strength', id: day.strength.id };
  if (day.doneExtraId) return { kind: 'activity', id: day.doneExtraId };
  if (day.type !== 'rest' && day.id) return { kind: day.status === 'done' ? 'activity' : 'run', id: day.id };
  return day.strength ? { kind: 'strength', id: day.strength.id } : null;
}

/** Opens the page a day's tap leads to. */
export function openDayTap(router: Pick<ReturnType<typeof useRouter>, 'push'>, tap: DayTap): void {
  if (tap.kind === 'activity') router.push(`/activity/${tap.id}`);
  else if (tap.kind === 'strength') router.push({ pathname: '/workout/strength', params: { id: tap.id } });
  else router.push({ pathname: '/workout', params: { id: tap.id } });
}
