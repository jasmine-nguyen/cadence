import type { WeatherCondition, WorkoutDetailReply, WorkoutStepBlock } from '@/api/server';
import { seedWorkout, seedWorkoutSteps } from '@/state/data';
import { dayLabels } from '@/state/dates';
import { IntervalStep, SkipReason, Units, WorkoutBlock } from '@/state/types';
import { formatDistance } from '@/state/units';
import { RunGuidance, runGuidance } from './runTarget';
import type { WorkoutHeader } from './WorkoutPage';
import { heartRateBand, stepLength, stepName } from './stepFormat';

/** The skip sheet's reasons, also shown in the "Skipped · …" note. Values match the database's skip_reason. */
export const REASONS: { value: SkipReason; label: string }[] = [
  { value: 'not-up-to-it', label: 'Not feeling up to it' },
  { value: 'too-busy', label: 'Too busy today' },
  { value: 'injury', label: 'Injury or not recovered' },
];

/** The skip sheet's line when the run is already on the watch (today's, or tomorrow's from 10pm): a skip can't take
 * it off. */
export const SKIP_WATCH_NOTE = 'This run stays on your watch. Just ignore it.';

/** Under the watch hint for a walk she added: it goes to the watch as a run workout, as COROS can't plan walks. */
export const WALK_WATCH_NOTE = 'COROS will show this as a run.';

/** What Workout Detail shows, from the server's reply or from the seed (dev preview). */
export interface WorkoutView extends WorkoutHeader {
  canSkip: boolean;
  /** Its WHY TODAY line, e.g. why the nightly check eased it; null without one. */
  why: string | null;
  /** "Start this on your watch": only for a run still planned. */
  watchHint: boolean;
  /** Under the watch hint: a walk she added shows on COROS as a run. */
  watchNote: string | null;
  /** Shown in the skip sheet; null unless today's run is already on the watch. */
  skipWatchNote: string | null;
  blocks: WorkoutBlock[];
  /** How it should feel (with its no-heart-rate note): only for a planned easy session. */
  guidance: RunGuidance | null;
  /** From `GET /weather` for a planned run, or the seed preview's sample (no condition: a cloud). */
  weather?: { summary: string; detail: string; condition?: WeatherCondition };
}

function stepFromReply(step: WorkoutStepBlock['steps'][number], units: Units): IntervalStep {
  return {
    name: stepName(step),
    detail: [stepLength(step, units), heartRateBand(step)].filter(Boolean).join(' · '),
    kind: step.kind,
  };
}

function blockFromReply(block: WorkoutStepBlock, i: number, units: Units): WorkoutBlock {
  const steps = block.steps.map((step) => stepFromReply(step, units));
  const index = i + 1;
  if (block.header === 'warmup') return { index, header: 'warmup', title: 'Warm-Up', steps };
  if (block.header === 'repeat') return { index, header: 'repeat', repeat: block.repeat, steps };
  if (block.header === 'cooldown') return { index, header: 'plain', dimmed: true, steps };
  return { index, header: 'plain', steps };
}

export function workoutViewFromReply(reply: WorkoutDetailReply, units: Units): WorkoutView {
  const reason = REASONS.find((r) => r.value === reply.skipReason);
  return {
    // A run or walk she added has no plan week.
    weekLabel: reply.week ? `Week ${reply.week.number}` : reply.type === 'walk' ? 'Added walk' : 'Added run',
    ...dayLabels(reply.date),
    title: reply.title,
    meta: [
      reply.title,
      reply.distanceKm ? formatDistance(reply.distanceKm, units) : null,
      reply.minutes ? `~${reply.minutes} min` : null,
    ]
      .filter(Boolean)
      .join(' · '),
    canSkip: reply.canSkip,
    why: reply.why ?? null,
    statusNote:
      reply.status === 'skipped' ? `Skipped${reason ? ` · ${reason.label}` : ''}` : reply.status === 'missed' ? 'Missed' : null,
    watchHint: reply.status === 'planned',
    watchNote: reply.type === 'walk' ? WALK_WATCH_NOTE : null,
    skipWatchNote: reply.canSkip && reply.onWatchToday ? SKIP_WATCH_NOTE : null,
    blocks: reply.blocks.map((block, i) => blockFromReply(block, i, units)),
    guidance: runGuidance(reply),
  };
}

/** The designed sample run, for the dev preview (no id). */
export function workoutViewFromSeed(): WorkoutView {
  const w = seedWorkout;
  return {
    weekLabel: 'Week 1',
    dateLabel: '15 JUL 2026',
    weekdayLabel: 'WED',
    title: w.title,
    meta: `${w.title} · ${w.distanceLabel} · ${w.durationLabel}`,
    canSkip: true,
    why: null,
    statusNote: null,
    watchHint: true,
    watchNote: null,
    skipWatchNote: null,
    blocks: seedWorkoutSteps.map((block, i) => blockFromReply(block, i, 'km')),
    guidance: runGuidance({ status: 'planned', easySession: true, blocks: seedWorkoutSteps }),
    weather: w.weather,
  };
}
