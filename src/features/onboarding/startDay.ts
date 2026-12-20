import type { GoalDateEstimate } from '@/api/server';
import { calendarDay, dayMonth, isoDate, weekdayName } from '@/state/dates';

/** Every day she can start on (ISO), from the earliest the server takes to the latest, both included. */
export function startDayChoices(earliest: string, latest: string): string[] {
  const days: string[] = [];
  for (const day = calendarDay(earliest); isoDate(day) <= latest; day.setDate(day.getDate() + 1)) days.push(isoDate(day));
  return days;
}

/** "Tue 22 Dec". */
export function startDayLabel(iso: string): string {
  return `${weekdayName(iso)} ${dayMonth(iso)}`;
}

/** Which days a short week 1 has (weeks run Mon–Sun); null for a Monday start, a full week. */
export function weekOneNote(iso: string): string | null {
  const weekday = weekdayName(iso);
  if (weekday === 'Mon') return null;
  return weekday === 'Sun' ? 'Week 1 is just Sunday' : `Week 1 is ${weekday}–Sun`;
}

/** Her picked start day while the server still offers it, else the earliest (the default). */
export function effectiveStartDay(picked: string | undefined, estimate: GoalDateEstimate): string {
  const { earliestStartDate, latestStartDate } = estimate;
  return picked && picked >= earliestStartDate && picked <= latestStartDate ? picked : earliestStartDate;
}
