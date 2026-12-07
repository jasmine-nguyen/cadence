import type { AddRunBody } from '@/api/server';
import { calendarDay, dayMonth, isoDate, titleCaseWeekday, WEEKDAYS } from '@/state/dates';
import { Units } from '@/state/types';
import { kmFromUnits } from '@/state/units';

/** The sheet's minute choices; the server takes 10–120 in steps of 5. */
export const MINUTE_CHOICES = [15, 20, 30, 45, 60];

/** The sheet's distance choices, in her units (km or mi); the server takes 1–30 km. */
export const DISTANCE_CHOICES = [2, 3, 5, 8, 10];

/** The latest day a run can be added: the nightly watch update covers tomorrow to a week ahead. */
const LATEST_DAYS_AHEAD = 7;

/** Shown in the sheet: today's run can't reach the watch, and the nightly check saves it anyway. */
export const TODAY_NOTE = "Today's run? Just go: your run is saved tonight.";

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
  const weekAhead = calendarDay(today);
  weekAhead.setDate(weekAhead.getDate() + LATEST_DAYS_AHEAD);
  const last = lastPlanDay < isoDate(weekAhead) ? calendarDay(lastPlanDay) : weekAhead;
  const days: AddableDay[] = [];
  for (const d = calendarDay(firstPlanDay > addFrom ? firstPlanDay : addFrom); d <= last; d.setDate(d.getDate() + 1)) {
    days.push({ date: isoDate(d), label: `${titleCaseWeekday(WEEKDAYS[d.getDay()])} ${d.getDate()}` });
  }
  return days;
}

/** Why the sheet has no day to offer: the plan starts more than a week ahead, or its last day has gone by. */
export function noDayNote(addFrom: string, firstPlanDay: string): string {
  return firstPlanDay > addFrom
    ? `Your plan starts on ${dayMonth(firstPlanDay)}. You can add a run from a week before.`
    : 'Your plan has no days left to add a run to.';
}

export type RunLength = 'time' | 'distance';

/** The `POST /workouts` body: minutes, or a distance picked in her units and sent as km. */
export function addRunBody(id: string, date: string, length: RunLength, amount: number, units: Units): AddRunBody {
  return length === 'time' ? { id, date, minutes: amount } : { id, date, distanceKm: kmFromUnits(amount, units) };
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
    : "That day can't take another run. Pick another day.";
}
