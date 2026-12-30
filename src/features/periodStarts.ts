import { addPeriodStart, changePeriodStart, fetchPeriodStarts, type PeriodSource, type PeriodStart } from '@/api/server';
import { addIsoDays, isoDaysBetween, weekdayDayMonth } from '@/state/dates';

/** How far back the fix-date sheet goes: today and the 14 days before it. */
const DAYS_BACK = 14;

export interface PeriodDayOption {
  /** ISO date, sent to the server. */
  date: string;
  /** "Today", "Yesterday", then "Tue 1 Dec". */
  label: string;
}

function dayLabel(iso: string, today: string): string {
  if (iso === today) return 'Today';
  if (iso === addIsoDays(today, -1)) return 'Yesterday';
  return weekdayDayMonth(iso);
}

/** The days she can move a start to, newest first. */
export function periodDayOptions(today: string): PeriodDayOption[] {
  return isoDaysBetween(addIsoDays(today, -DAYS_BACK), today)
    .reverse()
    .map((date) => ({ date, label: dayLabel(date, today) }));
}

/**
 * Which way to log Settings → Cycle shows, one at a time: `byHand` (not connected to Apple Health), `health` (dates come
 * from Health, no hand logging) or `healthEmpty` (connected but Health's last read found nothing: say what to check
 * and offer to log here instead). `found` is the Health sync's last result.
 */
export function cycleRows(source: PeriodSource, found: boolean | null): 'byHand' | 'health' | 'healthEmpty' {
  if (source === 'app') return 'byHand';
  return found === false ? 'healthEmpty' : 'health';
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
