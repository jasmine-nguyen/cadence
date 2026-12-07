import type { AddRunBody } from '@/api/server';
import { calendarDay, isoDate, titleCaseWeekday, WEEKDAYS } from '@/state/dates';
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
 * The days she can add a run to: from `addFrom` (the server's, after the 10pm rule) to `today` + 7, or the plan's
 * last day if that's sooner (the server refuses a run after it).
 */
export function addableDays(addFrom: string, today: string, lastPlanDay: string): AddableDay[] {
  const weekAhead = calendarDay(today);
  weekAhead.setDate(weekAhead.getDate() + LATEST_DAYS_AHEAD);
  const last = lastPlanDay < isoDate(weekAhead) ? calendarDay(lastPlanDay) : weekAhead;
  const days: AddableDay[] = [];
  for (const d = calendarDay(addFrom); d <= last; d.setDate(d.getDate() + 1)) {
    days.push({ date: isoDate(d), label: `${titleCaseWeekday(WEEKDAYS[d.getDay()])} ${d.getDate()}` });
  }
  return days;
}

export type RunLength = 'time' | 'distance';

/** The `POST /workouts` body: minutes, or a distance picked in her units and sent as km. */
export function addRunBody(id: string, date: string, length: RunLength, amount: number, units: Units): AddRunBody {
  return length === 'time' ? { id, date, minutes: amount } : { id, date, distanceKm: kmFromUnits(amount, units) };
}

/**
 * What to send: the failed attempt again when nothing changed (a retry after a lost reply never saves a second run),
 * else `next` with its new id (the server refuses a reused id with another day or length).
 */
export function retryOrNewRun(failed: AddRunBody | null, next: AddRunBody): AddRunBody {
  const sameRun = failed && JSON.stringify({ ...failed, id: '' }) === JSON.stringify({ ...next, id: '' });
  return sameRun ? failed : next;
}
