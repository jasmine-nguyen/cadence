import type { StrengthDetailReply, StrengthExercise, StrengthResults } from '@/api/server';
import { dayLabels } from '@/state/dates';
import { kgLifted } from '@/state/strengthProgress';
import type { WorkoutHeader } from './WorkoutPage';

/** Shown in place of a strength day's exercises until the coach has written them. */
export const NO_EXERCISES_YET = "Your coach hasn't written the exercises yet.";

type StrengthSet = StrengthExercise['sets'][number];
type DoneSet = StrengthResults['exercises'][number]['sets'][number];

/** Runs of alike sets in a row, as one set and how many times it's done. */
function groupSets<T>(sets: T[], alike: (a: T, b: T) => boolean) {
  const groups: { count: number; set: T }[] = [];
  for (const set of sets) {
    const last = groups[groups.length - 1];
    if (last && alike(last.set, set)) last.count += 1;
    else groups.push({ count: 1, set });
  }
  return groups;
}

const sameLoad = (a: StrengthSet, b: StrengthSet) => a.reps === b.reps && a.weight === b.weight;

/** "3 × 10 @ 5 kg"; a bodyweight set has no weight. */
const loadLabel = (count: number, reps: number | string, weight: number) =>
  `${count} × ${reps}${weight ? ` @ ${weight} kg` : ''}`;

/** An exercise's sets in one line, equal ones grouped: "2 × 10 @ 5 kg, 1 × 8 @ 6 kg". */
export function exerciseDetail(exercise: StrengthExercise): string {
  return groupSets(exercise.sets, sameLoad)
    .map(({ count, set }) => loadLabel(count, set.reps, set.weight))
    .join(', ');
}

/** An exercise's sets as the strength page lists them: each group's load, then its rest after a set. */
function setLines(exercise: StrengthExercise): { load: string; rest: string | null }[] {
  return groupSets(exercise.sets, (a, b) => sameLoad(a, b) && a.rest === b.rest).map(({ count, set }) => ({
    load: loadLabel(count, set.reps, set.weight) + (set.weight ? '' : ' · bodyweight'),
    rest: set.rest ? `${set.rest} s rest` : null,
  }));
}

/** A done exercise's sets, equal ones grouped: "2 × 10 of 10 reps @ 5 kg"; reps the machine didn't count say so. */
export function doneSetLines(sets: DoneSet[]): { load: string; rest: string | null }[] {
  const alike = (a: DoneSet, b: DoneSet) =>
    a.reps === b.reps && a.targetReps === b.targetReps && a.weightKg === b.weightKg;
  return groupSets(sets, alike).map(({ count, set }) => ({
    load:
      set.reps === null
        ? 'Bodyweight · not counted'
        : loadLabel(count, set.targetReps === null ? `${set.reps} reps` : `${set.reps} of ${set.targetReps} reps`, set.weightKg),
    rest: null,
  }));
}

/** What the strength page shows, from the server's reply. */
export interface StrengthView extends WorkoutHeader {
  why: string | null;
  /** "What you lifted" once the GM2's results are in, else "Exercises" (the plan). */
  exercisesHeading: string;
  /** `exerciseId` on a done exercise only: it opens that exercise's page. `note`: why a planned exercise's weight or
   * reps changed since last time, or a done one's top heart rate and form scores. */
  exercises: {
    title: string;
    exerciseId?: number;
    sets: { load: string; rest: string | null }[];
    note?: string;
  }[];
  canSkip: boolean;
  canMarkDone: boolean;
}

const STATUS_NOTES: Partial<Record<StrengthDetailReply['status'], string>> = {
  done: 'Done',
  skipped: 'Skipped',
  onhold: 'On hold while your plan is paused',
  past: 'Not marked done',
};

/** "Strength · 32 min · 1,240 kg lifted · 210 kcal" once the GM2's results are in, else the planned
 * "Strength · ~30 min". */
function strengthMeta(reply: StrengthDetailReply): string {
  const results = reply.results;
  const minutes = results?.minutes == null ? `~${reply.minutes} min` : `${results.minutes} min`;
  const volume = results?.volumeKg ? ` · ${kgLifted(results.volumeKg)}` : '';
  const calories = results?.calories ? ` · ${results.calories} kcal` : '';
  return `Strength · ${minutes}${volume}${calories}`;
}

/** A done exercise's "Top heart rate 150 bpm · Control 4 · Balance 5 · Steadiness 3", leaving out what the GM2
 * didn't record; undefined with nothing recorded. */
function doneExerciseNote(exercise: StrengthResults['exercises'][number]): string | undefined {
  const topHeartRate = Math.max(0, ...exercise.sets.map((set) => set.maxHeartRate ?? 0));
  const scores = exercise.scores;
  const parts = [
    topHeartRate ? `Top heart rate ${topHeartRate} bpm` : null,
    scores?.control ? `Control ${scores.control}` : null,
    scores?.balance ? `Balance ${scores.balance}` : null,
    scores?.steadiness ? `Steadiness ${scores.steadiness}` : null,
  ].filter((part) => part !== null);
  return parts.length ? parts.join(' · ') : undefined;
}

export function strengthViewFromReply(reply: StrengthDetailReply): StrengthView {
  const results = reply.results;
  return {
    weekLabel: `Week ${reply.week.number}`,
    ...dayLabels(reply.date),
    title: reply.title,
    meta: strengthMeta(reply),
    statusNote: STATUS_NOTES[reply.status] ?? null,
    why: reply.why,
    exercisesHeading: results ? 'What you lifted' : 'Exercises',
    exercises: results
      ? results.exercises.map((exercise) => ({
          title: exercise.title,
          exerciseId: exercise.id,
          sets: doneSetLines(exercise.sets),
          note: doneExerciseNote(exercise),
        }))
      : reply.exercises.map((exercise) => ({
          title: exercise.title,
          sets: setLines(exercise),
          note: reply.progress?.[String(exercise.id)],
        })),
    canSkip: reply.canSkip,
    canMarkDone: reply.canMarkDone,
  };
}
