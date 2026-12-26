/** Calendar-day helpers for the server's ISO dates, shared by the screens' view mappers. */

export const WEEKDAYS = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'];
export const WEEKDAY_NAMES = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const MONTH_NAMES = [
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

/** A workout page's date line: "2 DEC 2026" and "WED". */
export function dayLabels(iso: string): { dateLabel: string; weekdayLabel: string } {
  const d = calendarDay(iso);
  return { dateLabel: `${dayMonth(iso).toUpperCase()} ${d.getFullYear()}`, weekdayLabel: WEEKDAYS[d.getDay()] };
}

/** "December 2026". */
export function monthYear(iso: string): string {
  const d = calendarDay(iso);
  return `${MONTH_NAMES[d.getMonth()]} ${d.getFullYear()}`;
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

/** A day row's or strip day's labels: "2026-12-28" → MON, 28 and the ISO date. */
export function weekdayAndDate(iso: string): { weekday: string; date: number; isoDate: string } {
  const d = calendarDay(iso);
  return { weekday: WEEKDAYS[d.getDay()], date: d.getDate(), isoDate: iso };
}

/** The Monday (ISO) of the Mon–Sun week `iso` is in. */
export function mondayOf(iso: string): string {
  return addIsoDays(iso, -((calendarDay(iso).getDay() + 6) % 7));
}

/** "Wednesday 25 Nov". */
export function longDayMonth(iso: string): string {
  return `${WEEKDAY_NAMES[calendarDay(iso).getDay()]} ${dayMonth(iso)}`;
}

/** Every `stepDays`-th day (ISO) from `from` up to `to`, both included. */
export function isoDaysBetween(from: string, to: string, stepDays = 1): string[] {
  const days: string[] = [];
  for (let day = from; day <= to; day = addIsoDays(day, stepDays)) days.push(day);
  return days;
}

/** The first day (ISO) of the month `iso` is in. */
export function monthStart(iso: string): string {
  return `${iso.slice(0, 8)}01`;
}

/** The first day (ISO) of every month from the one `from` is in to the one `to` is in. */
export function monthsBetween(from: string, to: string): string[] {
  const months: string[] = [];
  // 31 days after a 1st is always in the next month.
  for (let month = monthStart(from); month <= to; month = monthStart(addIsoDays(month, 31))) months.push(month);
  return months;
}

/** A month (its first day, ISO) as Mon–Sun weeks of ISO dates; null outside the month. */
export function monthWeeks(month: string): (string | null)[][] {
  const monday = mondayOf(month);
  const weeks: (string | null)[][] = [];
  for (let start = monday; start.slice(0, 7) <= month.slice(0, 7); start = addIsoDays(start, 7)) {
    weeks.push(
      isoDaysBetween(start, addIsoDays(start, 6)).map((day) => (day.slice(0, 7) === month.slice(0, 7) ? day : null)),
    );
  }
  return weeks;
}
