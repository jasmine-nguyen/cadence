import type { AddRunBody } from '@/api/server';
import { addIsoDays, calendarDay, dayMonth, isoDaysBetween, weekdayName } from '@/state/dates';
import { Units } from '@/state/types';
import { kmFromUnits } from '@/state/units';

/** The sheet's minute choices; the server takes 10–120 in steps of 5. */
export const MINUTE_CHOICES = [15, 20, 30, 45, 60];

/** The sheet's distance choices, in her units (km or mi); the server takes 1–30 km. */
export const DISTANCE_CHOICES = [2, 3, 5, 8, 10];

/** The latest day a run or walk can be added: the nightly watch update covers tomorrow to a week ahead. */
const LATEST_DAYS_AHEAD = 7;

/** Shown in the sheet: today's run can't reach the watch, and the nightly check saves it anyway. */
export const TODAY_NOTE = "Today's run? Just go: your run is saved tonight. A walk started on the watch is too.";

export interface AddableDay {
  /** ISO date, sent to the server. */
  date: string;
  /** "Thu 3". */
  label: string;
}

/**
 * The days she can add a run to: from `addFrom` (the server's, after the 10pm rule) or the plan's first day, whichever
 * is later, to `today` + 7 or the plan's last day, whichever is sooner (the server refuses a run outside the plan).
 */
export function addableDays(addFrom: string, today: string, firstPlanDay: string, lastPlanDay: string): AddableDay[] {
  const weekAhead = addIsoDays(today, LATEST_DAYS_AHEAD);
  const last = lastPlanDay < weekAhead ? lastPlanDay : weekAhead;
  return isoDaysBetween(firstPlanDay > addFrom ? firstPlanDay : addFrom, last).map((date) => ({
    date,
    label: `${weekdayName(date)} ${calendarDay(date).getDate()}`,
  }));
}

/** Why the sheet has no day to offer: the plan starts more than a week ahead, or its last day has gone by. */
export function noDayNote(addFrom: string, firstPlanDay: string): string {
  return firstPlanDay > addFrom
    ? `Your plan starts on ${dayMonth(firstPlanDay)}. You can add a run from a week before.`
    : 'Your plan has no days left to add a run to.';
}

export type RunLength = 'time' | 'distance';

/** What she adds: an easy run or a walk. */
export type AddedKind = 'run' | 'walk';

/** Shown in the sheet with Walk picked: COROS can't plan walks, so it goes to the watch as a run workout. */
export const WALK_NOTE =
  "It goes to your watch as a run workout, as COROS can't plan walks. Start it from the watch's calendar entry so " +
  "Cadence can match it. COROS will show it as a run; Cadence keeps it as a walk. A walk started on its own isn't " +
  'matched.';

/** The `POST /workouts` body: its kind, and minutes or a distance picked in her units and sent as km. */
export function addRunBody(
  id: string,
  date: string,
  kind: AddedKind,
  length: RunLength,
  amount: number,
  units: Units,
): AddRunBody {
  return length === 'time'
    ? { id, date, type: kind, minutes: amount }
    : { id, date, type: kind, distanceKm: kmFromUnits(amount, units) };
}

/**
 * What to send: `next` with the failed attempt's id when there is one, even with another day or length. That
 * attempt may have saved with its reply lost: the server then answers a changed retry with 409 'id already used for
 * another run' instead of saving a second run.
 */
export function retryOrNewRun(failed: AddRunBody | null, next: AddRunBody): AddRunBody {
  return failed ? { ...next, id: failed.id } : next;
}

/** The refusal (409) to show: the earlier try already saved (a retry after a lost reply), or the day can't take it. */
export function addRunRefusedMessage(code?: string): string {
  return code === 'id already used for another run'
    ? "Your earlier try was saved, so this one wasn't. It's on your plan now."
    : "That day can't take it. Pick another day.";
}
