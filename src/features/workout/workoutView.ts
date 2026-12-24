import type { WeatherCondition, WorkoutDetailReply, WorkoutStepBlock } from '@/api/server';
import { seedWorkout, seedWorkoutSteps } from '@/state/data';
import { calendarDay, MONTHS, WEEKDAYS } from '@/state/dates';
import { IntervalStep, SkipReason, Units, WorkoutBlock } from '@/state/types';
import { formatDistance } from '@/state/units';
import { RunGuidance, runGuidance } from './runTarget';
import { heartRateBand, stepLength, stepName } from './stepFormat';

/** The skip sheet's reasons, also shown in the "Skipped · …" note. Values match the database's skip_reason. */
export const REASONS: { value: SkipReason; label: string }[] = [
  { value: 'not-up-to-it', label: 'Not feeling up to it' },
  { value: 'too-busy', label: 'Too busy today' },
  { value: 'injury', label: 'Injury / not recovered' },
];

/** The skip sheet's line when the run is already on the watch (today's, or tomorrow's from 10pm): a skip can't take
 * it off. */
export const SKIP_WATCH_NOTE = 'This run stays on your watch. Just ignore it.';

/** What Workout Detail shows, from the server's reply or from the seed (dev preview). */
export interface WorkoutView {
  weekLabel: string;
  /** "2 DEC 2026". */
  dateLabel: string;
  /** "WED". */
  weekdayLabel: string;
  title: string;
  /** Distance in her units, e.g. "Easy run · 2.0 km · ~15 min". */
  meta: string;
  canSkip: boolean;
  /** "Skipped · Too busy today", or "Missed"; null unless she skipped it or the nightly check saved it missed. */
  statusNote: string | null;
  /** "Start this on your watch": only for a run still planned. */
  watchHint: boolean;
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

/** A workout page's date line: "2 DEC 2026" and "WED". */
export function dayLabels(iso: string): Pick<WorkoutView, 'dateLabel' | 'weekdayLabel'> {
  const d = calendarDay(iso);
  return {
    dateLabel: `${d.getDate()} ${MONTHS[d.getMonth()].toUpperCase()} ${d.getFullYear()}`,
    weekdayLabel: WEEKDAYS[d.getDay()],
  };
}

export function workoutViewFromReply(reply: WorkoutDetailReply, units: Units): WorkoutView {
  const reason = REASONS.find((r) => r.value === reply.skipReason);
  return {
    // A run she added has no plan week.
    weekLabel: reply.week ? `Week ${reply.week.number}` : 'Added run',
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
    statusNote:
      reply.status === 'skipped' ? `Skipped${reason ? ` · ${reason.label}` : ''}` : reply.status === 'missed' ? 'Missed' : null,
    watchHint: reply.status === 'planned',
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
    statusNote: null,
    watchHint: true,
    skipWatchNote: null,
    blocks: seedWorkoutSteps.map((block, i) => blockFromReply(block, i, 'km')),
    guidance: runGuidance({ status: 'planned', easySession: true, blocks: seedWorkoutSteps }),
    weather: w.weather,
  };
}
