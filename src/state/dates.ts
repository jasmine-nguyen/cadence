/** Calendar-day helpers for the server's ISO dates, shared by the screens' view mappers. */

export const WEEKDAYS = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'];
export const WEEKDAY_NAMES = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
export const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** "MON" → "Mon". */
export function titleCaseWeekday(weekday: string): string {
  return weekday.charAt(0).toUpperCase() + weekday.slice(1).toLowerCase();
}

/** An ISO date (YYYY-MM-DD) as a local calendar day, so no time zone shifts it. */
export function calendarDay(iso: string): Date {
  const [year, month, day] = iso.split('-').map(Number);
  return new Date(year, month - 1, day);
}

/** An ISO date's short weekday: "2026-12-03" → "Thu". */
export function weekdayName(iso: string): string {
  return titleCaseWeekday(WEEKDAYS[calendarDay(iso).getDay()]);
}

/** A local calendar day as an ISO date (YYYY-MM-DD). */
export function isoDate(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** "Goal · 20 Dec"; null without a goal date. */
export function goalDateLabel(iso: string | null): string | null {
  return iso ? `Goal · ${dayMonth(iso)}` : null;
}

/** "20 Nov". */
export function dayMonth(iso: string): string {
  const d = calendarDay(iso);
  return `${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

/** "Tue 22 Dec". */
export function weekdayDayMonth(iso: string): string {
  const d = calendarDay(iso);
  return `${titleCaseWeekday(WEEKDAYS[d.getDay()])} ${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

/** The ISO date `days` calendar days after `iso` (before it when negative). */
export function addIsoDays(iso: string, days: number): string {
  const d = calendarDay(iso);
  d.setDate(d.getDate() + days);
  return isoDate(d);
}

/** Every `stepDays`-th day (ISO) from `from` up to `to`, both included. */
export function isoDaysBetween(from: string, to: string, stepDays = 1): string[] {
  const days: string[] = [];
  for (let day = from; day <= to; day = addIsoDays(day, stepDays)) days.push(day);
  return days;
}
