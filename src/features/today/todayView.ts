import type { TodayReply, TodayWorkout } from '@/api/server';
import { seedPlan, seedWorkout } from '@/state/data';
import { WeekDay } from '@/state/types';

/** What the Today components show, from the server's reply or from the seed data (dev preview). */
export interface TodayView {
  strip: WeekDay[];
  weekLabel: string;
  weekNumber: number;
  /** Week ring fill, 0–1; undefined keeps the header's designed mock value. */
  progress?: number;
  overview: { workoutsDone: number; workoutsTotal: number; minutesDone: number; minutesPlanned: number };
  /** Today's run; null on a rest day. */
  workout: TodayCard | null;
}

export interface TodayCard {
  title: string;
  dateLabel: string;
  /** "~40 min"; empty when the run has no planned minutes. */
  metaLabel: string;
  /** The WHY TODAY briefing; null hides the panel. */
  why: string | null;
}

const WEEKDAYS = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'];
const WEEKDAY_NAMES = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** An ISO date (YYYY-MM-DD) as a local calendar day, so no time zone shifts it. */
function calendarDay(iso: string): Date {
  const [year, month, day] = iso.split('-').map(Number);
  return new Date(year, month - 1, day);
}

/** "Wednesday 25 Nov". */
function dateLabel(iso: string): string {
  const d = calendarDay(iso);
  return `${WEEKDAY_NAMES[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

function cardFromReply(workout: TodayWorkout): TodayCard {
  return {
    title: workout.title,
    dateLabel: dateLabel(workout.date),
    metaLabel: workout.minutes ? `~${workout.minutes} min` : '',
    why: workout.why,
  };
}

/** The real-data view. Only for a reply with a plan ('empty' has nothing to show). */
export function todayViewFromReply(reply: Exclude<TodayReply, { state: 'empty' }>): TodayView {
  const { week } = reply;
  return {
    strip: reply.strip.map((day) => {
      const d = calendarDay(day.date);
      return {
        weekday: WEEKDAYS[d.getDay()],
        date: d.getDate(),
        dot: day.dot ?? undefined,
        isToday: day.dot === 'today',
      };
    }),
    weekLabel: `Week ${week.number}/${week.total}`,
    weekNumber: week.number,
    progress: week.workoutsTotal ? week.workoutsDone / week.workoutsTotal : 0,
    overview: {
      workoutsDone: week.workoutsDone,
      workoutsTotal: week.workoutsTotal,
      minutesDone: week.minutesDone,
      minutesPlanned: week.minutesPlanned,
    },
    workout: reply.workout ? cardFromReply(reply.workout) : null,
  };
}

/** The seeded view the dev switcher previews when the real data doesn't support the chosen state. */
export function todayViewFromSeed(): TodayView {
  return {
    strip: seedPlan.week,
    weekLabel: `Week ${seedPlan.currentWeek}/${seedPlan.totalWeeks}`,
    weekNumber: seedPlan.currentWeek,
    overview: {
      workoutsDone: seedPlan.progress.workoutsDone,
      workoutsTotal: seedPlan.progress.workoutsTotal,
      minutesDone: 24,
      minutesPlanned: 96,
    },
    workout: {
      title: seedWorkout.title,
      dateLabel: seedWorkout.dateLabel,
      metaLabel: seedWorkout.durationLabel,
      why: seedWorkout.why,
    },
  };
}
