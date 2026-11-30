/** Calendar-day helpers for the server's ISO dates, shared by the screens' view mappers. */

export const WEEKDAYS = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'];
export const WEEKDAY_NAMES = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
export const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** An ISO date (YYYY-MM-DD) as a local calendar day, so no time zone shifts it. */
export function calendarDay(iso: string): Date {
  const [year, month, day] = iso.split('-').map(Number);
  return new Date(year, month - 1, day);
}

/** "20 Nov". */
export function dayMonth(iso: string): string {
  const d = calendarDay(iso);
  return `${d.getDate()} ${MONTHS[d.getMonth()]}`;
}
