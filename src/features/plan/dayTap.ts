import { PlanDay } from '@/state/types';

/** What a tap on a day in Plan's week list opens; null: nothing (a rest day). */
export type DayTap =
  | { kind: 'added'; id: string }
  | { kind: 'markDone' }
  | { kind: 'run'; id: string }
  | { kind: 'activity'; id: string }
  | null;

/**
 * A tap on a day opens, in this order: a run she added that isn't done yet (its run page), a past strength day she
 * can still mark done (the confirm), else the day's plan run: its run page (planned, missed or skipped), or for a
 * done run its activity page, as Today does, since that shows what she actually ran. A rest day opens nothing,
 * including one showing a done extra run (it has no plan id).
 */
export function dayTap(day: PlanDay | undefined): DayTap {
  if (!day) return null;
  if (day.addedRunId) return { kind: 'added', id: day.addedRunId };
  if (day.strength?.markDoneId) return { kind: 'markDone' };
  if (day.type === 'rest' || !day.id) return null;
  return day.status === 'done' ? { kind: 'activity', id: day.id } : { kind: 'run', id: day.id };
}
