/** Calendar-day helpers for the server's ISO dates, shared by the screens' view mappers. */

export const WEEKDAYS = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'];
export const WEEKDAY_NAMES = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
export const MONTH_NAMES = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
];
export const MONTHS = MONTH_NAMES.map((name) => name.slice(0, 3));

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

/** "20 November". */
export function dayFullMonth(iso: string): string {
  const d = calendarDay(iso);
  return `${d.getDate()} ${MONTH_NAMES[d.getMonth()]}`;
}
