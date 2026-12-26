import type { PlanReply } from '@/api/server';
import { addIsoDays, isoDaysBetween, mondayOf, weekdayAndDate } from '@/state/dates';
import { WeekDay } from '@/state/types';
import { TodayView, weekFill } from './todayView';

/** One page of Today's week strip. */
export interface StripWeek {
  /** ISO date of its Monday: the page's key. */
  monday: string;
  /** The plan week's number, to open it in Plan. */
  number: number;
  /** "Week 2/10". */
  label: string;
  /** Week ring fill, 0–1. */
  progress: number;
  days: WeekDay[];
}

/**
 * The weeks the strip swipes through, oldest first: every plan week, with this week as `GET /today` sent it (`view`),
 * even when it's outside the plan (before its first week). Other weeks show `GET /plan`'s dots and run counts, made
 * by the server's one rule; an older server without them gives no dots and an empty ring.
 */
export function stripWeeks(
  view: Pick<TodayView, 'strip' | 'weekNumber' | 'weekLabel' | 'progress'>,
  plan: PlanReply,
  today: string,
): StripWeek[] {
  const thisMonday = mondayOf(today);
  const others = plan.weeks
    // A mid-week start leaves days out of week 1, but every week ends on its Sunday.
    .map((week) => ({ week, monday: mondayOf(week.days[week.days.length - 1].date) }))
    .filter(({ monday }) => monday !== thisMonday)
    .map(({ week, monday }) => {
      const byDate = new Map(week.days.map((day) => [day.date, day]));
      return {
        monday,
        number: week.number,
        label: `Week ${week.number}/${plan.weeks.length}`,
        progress: weekFill({ workoutsDone: week.workoutsDone ?? 0, workoutsTotal: week.workoutsTotal ?? 0 }),
        days: isoDaysBetween(monday, addIsoDays(monday, 6)).map((iso) => {
          const day = byDate.get(iso);
          return { ...weekdayAndDate(iso), dot: day?.dot ?? undefined, dotFor: day?.dotFor ?? undefined };
        }),
      };
    });
  const thisWeek = {
    monday: thisMonday,
    number: view.weekNumber,
    label: view.weekLabel,
    progress: view.progress,
    days: view.strip,
  };
  return [...others, thisWeek].sort((a, b) => (a.monday < b.monday ? -1 : 1));
}
