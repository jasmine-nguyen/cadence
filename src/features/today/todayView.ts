import type { TodayPaused, TodayReply, TodayResult, TodayWorkout } from '@/api/server';
import { seedPlan, seedResult, seedWorkout } from '@/state/data';
import { formatKm } from '@/state/journey';
import { TodayState, WeekDay } from '@/state/types';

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
  /** Today's done run as shown on the completed card; null unless it's done. */
  result: { distance: string; time: string; pace: string } | null;
  /** The "Nice work" line after a done run. */
  briefing: string;
  /** Where she left off; null unless the plan is paused. */
  paused: {
    /** "20 Nov"; null when no pause date was saved. */
    pausedOn: string | null;
    week: number;
    totalWeeks: number;
    workoutsDone: number;
    workoutsTotal: number;
    streak: number;
  } | null;
}

/** A neutral "Nice work" line on real data until the coach replies to each run (CAD-1). */
const DONE_BRIEFING = 'Run saved from your watch. Rest up and recover well before the next one.';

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

/** "20 Nov". */
function dayMonth(iso: string): string {
  const d = calendarDay(iso);
  return `${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

/** Seconds as "24:12", or "1:04:12" from an hour. */
function clock(seconds: number): string {
  const s = Math.round(seconds);
  const mmss = `${Math.floor((s % 3600) / 60)}:${String(s % 60).padStart(2, '0')}`;
  return s >= 3600 ? `${Math.floor(s / 3600)}:${mmss.padStart(5, '0')}` : mmss;
}

function resultFromReply(result: TodayResult): NonNullable<TodayView['result']> {
  return {
    distance: result.distanceKm ? `${formatKm(result.distanceKm)} km` : '—',
    time: result.durationS ? clock(result.durationS) : '—',
    pace: result.avgPaceSPerKm ? `${clock(result.avgPaceSPerKm)} /km` : '—',
  };
}

function pausedFromReply(paused: TodayPaused): NonNullable<TodayView['paused']> {
  return {
    pausedOn: paused.pausedOn ? dayMonth(paused.pausedOn) : null,
    week: paused.week,
    totalWeeks: paused.weeksTotal,
    workoutsDone: paused.planWorkoutsDone,
    workoutsTotal: paused.planWorkoutsTotal,
    streak: paused.streak,
  };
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
  const { number, total, ...overview } = reply.week;
  return {
    strip: reply.strip.map((day) => {
      const d = calendarDay(day.date);
      return {
        weekday: WEEKDAYS[d.getDay()],
        date: d.getDate(),
        dot: day.dot ?? undefined,
        isToday: day.isToday,
      };
    }),
    weekLabel: `Week ${number}/${total}`,
    weekNumber: number,
    progress: overview.workoutsTotal ? overview.workoutsDone / overview.workoutsTotal : 0,
    overview,
    workout: reply.workout ? cardFromReply(reply.workout) : null,
    result: reply.state === 'completed' ? resultFromReply(reply.result) : null,
    briefing: DONE_BRIEFING,
    paused: reply.state === 'paused' ? pausedFromReply(reply.paused) : null,
  };
}

/** The seeded view the dev switcher previews when the real data doesn't support the chosen state. */
export function todayViewFromSeed(state: TodayState): TodayView {
  const completed = state === 'completed';
  return {
    strip: seedPlan.week,
    weekLabel: `Week ${seedPlan.currentWeek}/${seedPlan.totalWeeks}`,
    weekNumber: seedPlan.currentWeek,
    overview: {
      // The completed preview counts today's seeded run as done.
      workoutsDone: seedPlan.progress.workoutsDone + (completed ? 1 : 0),
      workoutsTotal: seedPlan.progress.workoutsTotal,
      minutesDone: completed ? 48 : 24,
      minutesPlanned: 96,
    },
    workout: {
      title: seedWorkout.title,
      dateLabel: seedWorkout.dateLabel,
      metaLabel: seedWorkout.durationLabel,
      why: seedWorkout.why,
    },
    result: { distance: seedResult.distance, time: seedResult.time, pace: seedResult.pace },
    briefing: seedResult.briefing,
    paused: {
      pausedOn: '15 Jul',
      week: seedPlan.currentWeek,
      totalWeeks: seedPlan.totalWeeks,
      workoutsDone: seedPlan.progress.workoutsDone,
      workoutsTotal: seedPlan.progress.workoutsTotal,
      streak: seedPlan.progress.streak,
    },
  };
}
