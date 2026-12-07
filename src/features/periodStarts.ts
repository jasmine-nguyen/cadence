import { addPeriodStart, changePeriodStart, fetchPeriodStarts, type PeriodStart } from '@/api/server';
import { calendarDay, dayMonth, isoDate, weekdayName } from '@/state/dates';

/** How far back the fix-date sheet goes: today and the 14 days before it. */
const DAYS_BACK = 14;

export interface PeriodDayOption {
  /** ISO date, sent to the server. */
  date: string;
  /** "Today", "Yesterday", then "Tue 1 Dec". */
  label: string;
}

function dayLabel(iso: string, today: string): string {
  const yesterday = calendarDay(today);
  yesterday.setDate(yesterday.getDate() - 1);
  if (iso === today) return 'Today';
  if (iso === isoDate(yesterday)) return 'Yesterday';
  return `${weekdayName(iso)} ${dayMonth(iso)}`;
}

/** The days she can move a start to, newest first. */
export function periodDayOptions(today: string): PeriodDayOption[] {
  const d = calendarDay(today);
  const days: PeriodDayOption[] = [];
  for (let i = 0; i <= DAYS_BACK; i++, d.setDate(d.getDate() - 1)) {
    days.push({ date: isoDate(d), label: dayLabel(isoDate(d), today) });
  }
  return days;
}

/** Her latest start is today: "Period started today" is done. `starts` are newest first. */
export function loggedToday(starts: PeriodStart[], today: string): boolean {
  return starts[0]?.date === today;
}

/** The "Last period start" row's day, or null with none logged. */
export function lastStartLabel(starts: PeriodStart[], today: string): string | null {
  return starts[0] ? dayLabel(starts[0].date, today) : null;
}

/**
 * The start a pick in the fix-date sheet moves: her latest, when it's one of the sheet's days.
 * Null means the pick adds a new start, so last cycle's start is never overwritten.
 */
export function startToMove(starts: PeriodStart[], today: string): PeriodStart | null {
  const latest = starts[0];
  return latest && periodDayOptions(today).some((o) => o.date === latest.date) ? latest : null;
}

/**
 * Saves a pick in the fix-date sheet, moving or adding by a fresh read of her starts: the list on screen can be out
 * of date (a save whose reply was lost, then a reload that failed), and a pick must move that start, not add another.
 */
export async function savePeriodPick(date: string, today: string): Promise<void> {
  const latest = startToMove((await fetchPeriodStarts()).starts, today);
  await (latest ? changePeriodStart(latest.id, date) : addPeriodStart(date));
}
