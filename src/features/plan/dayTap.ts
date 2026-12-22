import { PlanDay } from '@/state/types';

/** What a tap on a day in Plan's week list opens; null: nothing (a rest day). */
export type DayTap =
  /** The run page. */
  | { kind: 'run'; id: string }
  /** A done run's activity page: what she actually ran, as Today opens. */
  | { kind: 'activity'; id: string }
  /** The "Mark … done?" question for a past strength day. */
  | { kind: 'markDone'; id: string; title: string }
  | null;

/**
 * A tap on a day opens, in this order: a run she added that isn't done yet, a past strength day she can still mark
 * done, else the day's plan run. A rest day opens nothing, including one showing a done extra run (it has no plan id).
 */
export function dayTap(day: PlanDay | undefined): DayTap {
  if (!day) return null;
  if (day.addedRunId) return { kind: 'run', id: day.addedRunId };
  if (day.strength?.markDoneId) return { kind: 'markDone', id: day.strength.markDoneId, title: day.strength.title };
  if (day.type === 'rest' || !day.id) return null;
  return { kind: day.status === 'done' ? 'activity' : 'run', id: day.id };
}
