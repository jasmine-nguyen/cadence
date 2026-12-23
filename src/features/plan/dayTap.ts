import { PlanDay } from '@/state/types';

/** Opens a run: its run page, or once done its activity page (what she actually ran, as Today opens). */
export type RunTap = { kind: 'run' | 'activity'; id: string };

/** What a tap on a day in Plan's week list does: open a run, or ask "Mark … done?" for a past strength day. */
export type DayTap = RunTap | { kind: 'markDone'; id: string; title: string };

/**
 * A tap on a day opens, in this order: a run she added that isn't done yet, a past strength day she can still mark
 * done, else the day's plan run. A rest day opens nothing (null), including one showing a done extra run (it has no plan id).
 */
export function dayTap(day: PlanDay | undefined): DayTap | null {
  if (!day) return null;
  if (day.addedRunId) return { kind: 'run', id: day.addedRunId };
  if (day.strength?.markDoneId) return { kind: 'markDone', id: day.strength.markDoneId, title: day.strength.title };
  if (day.type === 'rest' || !day.id) return null;
  return { kind: day.status === 'done' ? 'activity' : 'run', id: day.id };
}
