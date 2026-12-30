import type { StrengthDay, TodayPaused, TodayReply, TodayResult, TodayWorkout } from '@/api/server';
import { seedFinalWeek, seedPlan, seedResult, seedWorkout, seedWorkoutSteps } from '@/state/data';
import { dayMonth, goalDateLabel, longDayMonth, weekdayAndDate } from '@/state/dates';
import { TodayState, Units, WeekDay } from '@/state/types';
import { formatClock, formatDistance, formatPace } from '@/state/units';
import { RunGuidance, runGuidance, runTargetLine } from '@/features/workout/runTarget';
import { exerciseDetail } from '@/features/workout/strengthView';
import { WALK_WATCH_NOTE } from '@/features/workout/workoutView';

/** What the Today components show, from the server's reply or from the seed data (dev preview). */
export interface TodayView {
  /** Her local date, ISO; null on the seed preview. */
  today: string | null;
  strip: WeekDay[];
  weekLabel: string;
  weekNumber: number;
  /** Week ring fill, 0–1: runs done ÷ runs planned this week (0 with none). */
  progress: number;
  overview: { workoutsDone: number; workoutsTotal: number; minutesDone: number; minutesPlanned: number };
  /** Today's run; null on a rest day. */
  workout: TodayCard | null;
  /** Today's strength day still to do (or done); null without one. */
  strength: StrengthCard | null;
  /** Today's done run as shown on the completed card; null unless it's done. */
  result: { distance: string; time: string; pace: string } | null;
  /** The "Nice work" line after a done run. */
  briefing: string;
  /** She already said how today's done run felt: the Nice work card stops asking. */
  rated: boolean;
  /** The missed-runs check-in is due: the bell shows a badge. */
  checkInDue: boolean;
  /** Show the "ease the plan?" card. */
  easeOffer: boolean;
  /** "Goal · 20 Dec"; null without a goal date. */
  goalLabel: string | null;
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

/** The neutral "Nice work" line, the fallback when the server sends no message. */
const DONE_BRIEFING = 'Run saved from your watch. Rest up and recover well before the next one.';

export interface TodayCard {
  /** The run's id, for Workout Detail; missing on the seed preview. */
  id?: string;
  title: string;
  dateLabel: string;
  /** "~40 min", else the planned distance in her units; empty when the run has neither; "missed" once missed. */
  metaLabel: string;
  /** The nightly check saved it missed (Today shows it from 22:00): no watch hint, it's over. */
  missed: boolean;
  /** The WHY TODAY briefing; null hides the panel. */
  why: string | null;
  /** "Run 1 min at 122–137 bpm · walk 2 min": a planned run's main block; null otherwise or without steps. */
  target: string | null;
  /** How it should feel: a planned easy session only. */
  guidance: RunGuidance | null;
  /** Under the watch hint: a walk she added shows on COROS as a run. */
  watchNote: string | null;
}

export interface StrengthCard {
  title: string;
  /** A strength day still to do (not a done one): Skip and Mark done show. */
  toDo: boolean;
  /** Each exercise's name and sets ("3 × 10 @ 5 kg"); empty until the coach has written the workout. */
  exercises: { title: string; detail: string }[];
}

function strengthFromReply(strength: StrengthDay): StrengthCard {
  return {
    title: strength.title,
    toDo: strength.status === 'today',
    exercises: strength.exercises.map((exercise) => ({ title: exercise.title, detail: exerciseDetail(exercise) })),
  };
}

function resultFromReply(result: TodayResult, units: Units): NonNullable<TodayView['result']> {
  return {
    distance: result.distanceKm ? formatDistance(result.distanceKm, units) : '—',
    time: result.durationS ? formatClock(result.durationS) : '—',
    pace: result.avgPaceSPerKm ? formatPace(result.avgPaceSPerKm, units) : '—',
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

function cardFromReply(workout: TodayWorkout, units: Units): TodayCard {
  let metaLabel = '';
  if (workout.status === 'missed') metaLabel = 'missed'; // Plan's word for it
  else if (workout.minutes) metaLabel = `~${workout.minutes} min`;
  else if (workout.distanceKm) metaLabel = formatDistance(workout.distanceKm, units); // a run she added by distance
  return {
    id: workout.id,
    title: workout.title,
    dateLabel: longDayMonth(workout.date),
    metaLabel,
    missed: workout.status === 'missed',
    why: workout.why,
    target: workout.status === 'planned' ? runTargetLine(workout.blocks ?? [], units) : null, // older servers: none
    guidance: runGuidance(workout),
    watchNote: workout.type === 'walk' ? WALK_WATCH_NOTE : null,
  };
}

/** The real-data view, in her units. Only for a reply with a plan ('empty' has nothing to show). */
export function todayViewFromReply(reply: Exclude<TodayReply, { state: 'empty' }>, units: Units): TodayView {
  const { number, total, ...overview } = reply.week;
  return {
    today: reply.strip.find((day) => day.isToday)?.date ?? null,
    strip: reply.strip.map((day) => ({
      ...weekdayAndDate(day.date),
      dot: day.dot ?? undefined,
      dotFor: day.dotFor ?? undefined,
      isToday: day.isToday,
    })),
    weekLabel: `Week ${number}/${total}`,
    weekNumber: number,
    progress: weekFill(overview),
    overview,
    workout: reply.workout ? cardFromReply(reply.workout, units) : null,
    strength: reply.strength ? strengthFromReply(reply.strength) : null,
    result: reply.state === 'completed' ? resultFromReply(reply.result, units) : null,
    briefing: (reply.state === 'completed' && reply.result.coachMessage) || DONE_BRIEFING,
    // A server mid-release may still send only the old `felt`.
    rated: reply.state === 'completed' && !!(reply.result.effortRating || reply.result.felt),
    paused: reply.state === 'paused' ? pausedFromReply(reply.paused) : null,
    checkInDue: reply.state !== 'paused' && !!reply.checkIn?.due,
    easeOffer: reply.state !== 'paused' && reply.easeOffer,
    goalLabel: goalDateLabel(reply.targetDate),
  };
}

/** Runs done ÷ runs planned in a week; 0 with none planned. */
export function weekFill(o: { workoutsDone: number; workoutsTotal: number }): number {
  return o.workoutsTotal ? o.workoutsDone / o.workoutsTotal : 0;
}

/** The seeded view the dev switcher previews when the real data doesn't support the chosen state. */
export function todayViewFromSeed(state: TodayState): TodayView {
  const completed = state === 'completed';
  const finished = state === 'finished'; // the plan's last week, every run done
  const weekNumber = finished ? seedPlan.totalWeeks : seedPlan.currentWeek;
  const overview = {
    // The completed preview counts today's seeded run as done.
    workoutsDone: finished ? seedPlan.progress.workoutsTotal : seedPlan.progress.workoutsDone + (completed ? 1 : 0),
    workoutsTotal: seedPlan.progress.workoutsTotal,
    minutesDone: completed ? 48 : 24,
    minutesPlanned: 96,
  };
  return {
    today: null,
    strip: finished ? seedFinalWeek : seedPlan.week,
    weekLabel: `Week ${weekNumber}/${seedPlan.totalWeeks}`,
    weekNumber,
    progress: weekFill(overview),
    overview,
    workout: {
      title: seedWorkout.title,
      dateLabel: seedWorkout.dateLabel,
      metaLabel: seedWorkout.durationLabel,
      missed: false,
      why: seedWorkout.why,
      target: runTargetLine(seedWorkoutSteps, 'km'),
      guidance: runGuidance({ status: 'planned', easySession: true, blocks: seedWorkoutSteps }),
      watchNote: null,
    },
    strength: null,
    result: { distance: seedResult.distance, time: seedResult.time, pace: seedResult.pace },
    briefing: seedResult.briefing,
    rated: false,
    paused: {
      pausedOn: '15 Jul',
      week: seedPlan.currentWeek,
      totalWeeks: seedPlan.totalWeeks,
      workoutsDone: seedPlan.progress.workoutsDone,
      workoutsTotal: seedPlan.progress.workoutsTotal,
      streak: seedPlan.progress.streak,
    },
    checkInDue: false,
    easeOffer: false,
    goalLabel: null,
  };
}
