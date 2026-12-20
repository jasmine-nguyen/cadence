import type { WorkoutStepBlock } from '@/api/server';
import {
  PlanState,
  WeekDay,
  Workout,
  PlanWeek,
  SettingsState,
} from './types';
import { dayDistanceKm, formatKm } from './journey';
import { DEFAULT_REMINDER_TIME, DEFAULT_SHOE_THRESHOLD_KM, displayTime } from './settings';

/** Seed week strip (Mon 13 – Sun 19 Jul), Wed 15 = today. */
export const seedWeek: WeekDay[] = [
  { weekday: 'MON', date: 13, dot: 'done' },
  { weekday: 'TUE', date: 14 },
  { weekday: 'WED', date: 15, dot: 'today', isToday: true },
  { weekday: 'THU', date: 16 },
  { weekday: 'FRI', date: 17, dot: 'scheduled' },
  { weekday: 'SAT', date: 18 },
  { weekday: 'SUN', date: 19, dot: 'scheduled' },
];

export const seedPlan: PlanState = {
  currentWeek: 1,
  totalWeeks: 4,
  status: 'active',
  goalType: '5k',
  progress: {
    workoutsDone: 1,
    workoutsTotal: 4,
    distanceDone: 3,
    distanceTotal: 11,
    streak: 2,
  },
  week: seedWeek,
};

/** Today's structured Walk-Run session (matches Workout Detail mock). */
export const seedWorkout: Workout = {
  id: 'today',
  title: 'Walk-Run',
  dateLabel: 'Wednesday 15 Jul',
  distanceLabel: '2km',
  durationLabel: '~24 min',
  why: 'Second session back — short and easy on purpose. Keep the runs conversational so your legs adapt before we add distance.',
  weather: {
    temp: '13°',
    summary: '13° & cloudy at 6pm · good to go',
    detail: '0% rain — no need to reschedule',
  },
  blocks: [
    {
      index: 1,
      header: 'warmup',
      title: 'Warm-Up',
      steps: [{ label: '5 min walking warm-up', kind: 'walk' }],
    },
    {
      index: 2,
      header: 'repeat',
      repeat: 2,
      steps: [
        { label: '250m', detail: 'conversational', kind: 'run' },
        { label: '60s walking', kind: 'walk' },
        { label: '750m', detail: 'conversational', kind: 'run' },
        { label: '90s walking', kind: 'walk' },
      ],
    },
    {
      index: 3,
      header: 'plain',
      dimmed: true,
      steps: [{ label: '5 min walking cool-down', kind: 'walk' }],
    },
  ],
};

/** The seed run's watch steps in the server's shape (`GET /today`'s `workout.blocks`), so the dev preview builds
 * its target line and tips the way a real run does. */
const seedRun = (distanceM: number) =>
  ({ kind: 'run', effort: 'easy', durationS: null, distanceM, hrLow: 122, hrHigh: 137 }) as const;
const seedWalk = (durationS: number) => ({ kind: 'walk', effort: 'easy', durationS, hrLow: null, hrHigh: null }) as const;
export const seedWorkoutSteps: WorkoutStepBlock[] = [
  { header: 'warmup', repeat: 1, steps: [seedWalk(300)] },
  { header: 'repeat', repeat: 2, steps: [seedRun(250), seedWalk(60), seedRun(750), seedWalk(90)] },
  { header: 'cooldown', repeat: 1, steps: [seedWalk(300)] },
];

/** Completed-state result stats. */
export const seedResult = {
  distance: '2.04 km',
  time: '24:12',
  pace: '11:52 /km',
  briefing: "That's two down. Your easy pace is settling — Friday builds on this. Rest up tomorrow.",
};

/** Plan goal + per-week schedule (Plan / Calendar screen). */
export const planGoalTitle = 'Run 5K continuously';

export const seedWeeks: PlanWeek[] = [
  {
    index: 1,
    title: 'Ease back in',
    chip: 'inprogress',
    pips: ['done', 'rest', 'today', 'upcoming', 'upcoming'],
    days: [
      { weekday: 'MON', date: 13, type: 'run', title: 'Walk-Run', meta: '2.0 km · done', status: 'done' },
      { weekday: 'TUE', date: 14, type: 'rest', title: 'Rest day', meta: '', status: 'upcoming' },
      { weekday: 'WED', date: 15, type: 'run', title: 'Walk-Run', meta: '2 km · 24 min', status: 'today' },
      { weekday: 'FRI', date: 17, type: 'run', title: 'Walk-Run', meta: '2.5 km · 26 min', status: 'upcoming' },
      { weekday: 'SUN', date: 19, type: 'long', title: 'Long walk-run', meta: '3.0 km · longest this week', status: 'upcoming' },
    ],
  },
  {
    index: 2,
    title: 'Build the base',
    pips: ['upcoming', 'upcoming', 'upcoming', 'upcoming'],
    days: [
      { weekday: 'MON', date: 20, type: 'run', title: 'Walk-Run', meta: '2.5 km', status: 'upcoming' },
      { weekday: 'WED', date: 22, type: 'run', title: 'Walk-Run', meta: '3 km', status: 'upcoming' },
      { weekday: 'FRI', date: 24, type: 'run', title: 'Walk-Run', meta: '3 km', status: 'upcoming' },
      { weekday: 'SUN', date: 26, type: 'long', title: 'Long walk-run', meta: '4 km', status: 'upcoming' },
    ],
  },
  {
    index: 3,
    title: 'Longer runs',
    pips: ['upcoming', 'upcoming', 'upcoming', 'upcoming'],
    days: [
      { weekday: 'MON', date: 27, type: 'run', title: 'Walk-Run', meta: '3.5 km', status: 'upcoming' },
      { weekday: 'WED', date: 29, type: 'run', title: 'Walk-Run', meta: '4 km', status: 'upcoming' },
      { weekday: 'FRI', date: 31, type: 'run', title: 'Walk-Run', meta: '4 km', status: 'upcoming' },
      { weekday: 'SUN', date: 2, type: 'long', title: 'Long run', meta: '5 km', status: 'upcoming' },
    ],
  },
  {
    index: 4,
    title: 'Run 5K',
    chip: 'goal',
    pips: ['upcoming', 'upcoming', 'upcoming', 'goal'],
    days: [
      { weekday: 'MON', date: 3, type: 'run', title: 'Easy run', meta: '3 km', status: 'upcoming' },
      { weekday: 'WED', date: 5, type: 'run', title: 'Easy run', meta: '3 km', status: 'upcoming' },
      { weekday: 'FRI', date: 7, type: 'run', title: 'Shakeout', meta: '2 km', status: 'upcoming' },
      { weekday: 'SUN', date: 9, type: 'long', title: 'Run 5K', meta: 'goal session', status: 'upcoming' },
    ],
  },
];

// --- Finished plan (Today · Finished, Plan · Finished) -----------------------

/** Distance of the Week 4 goal session — its seeded `meta` has no number. */
const GOAL_SESSION_KM = 5;

/**
 * `seedWeeks` with every session done — the state after the final session.
 * Derived from `seedWeeks` so the two can't drift apart.
 */
export const seedFinishedWeeks: PlanWeek[] = seedWeeks.map((week) => ({
  ...week,
  chip: week.chip === 'goal' ? 'goal' : undefined,
  pips: week.pips.map((p) => (p === 'rest' ? 'rest' : 'done')),
  days: week.days.map((day) => {
    if (day.type === 'rest') return day;
    const isGoal = day.meta === 'goal session';
    const distanceKm = isGoal ? GOAL_SESSION_KM : dayDistanceKm(day);
    return {
      ...day,
      status: 'done',
      distanceKm,
      meta: `${formatKm(distanceKm)} km · ${isGoal ? 'goal reached' : 'done'}`,
    };
  }),
}));

/** Final week strip (Mon 3 – Sun 9 Aug), Sun 9 = today, goal session done. */
export const seedFinalWeek: WeekDay[] = [
  { weekday: 'MON', date: 3, dot: 'done' },
  { weekday: 'TUE', date: 4 },
  { weekday: 'WED', date: 5, dot: 'done' },
  { weekday: 'THU', date: 6 },
  { weekday: 'FRI', date: 7, dot: 'done' },
  { weekday: 'SAT', date: 8 },
  { weekday: 'SUN', date: 9, dot: 'done', isToday: true },
];

/** The goal session as shown on Today · Finished. */
export const seedGoalWorkout: Workout = {
  ...seedWorkout,
  id: 'goal',
  title: 'Run 5K',
  dateLabel: 'Sunday 9 Aug',
  distanceLabel: '5km',
  durationLabel: '~45 min',
  why: 'Goal day. Start slower than feels right and keep it conversational — finishing is the win.',
  blocks: [],
};

/** Goal-session result stats. */
export const seedGoalResult = {
  distance: '5.03 km',
  time: '44:10',
  pace: '8:47 /km',
};

/** Before `/me` arrives (and after sign out): what an empty profile shows. */
export const seedSettings: SettingsState = {
  dailyReminder: false,
  reminderTime: displayTime(DEFAULT_REMINDER_TIME),
  units: 'km',
  shoeThresholdKm: DEFAULT_SHOE_THRESHOLD_KM,
  lthrBpm: null,
  maxHrBpm: null,
  corosSyncedAt: null,
  watchSyncPending: false,
};
