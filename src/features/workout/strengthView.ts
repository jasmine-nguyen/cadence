import type { StrengthDetailReply, StrengthExercise } from '@/api/server';
import { dayLabels } from './workoutView';

/** Shown in place of a strength day's exercises until the coach has written them. */
export const NO_EXERCISES_YET = "Your coach hasn't written the exercises yet.";

type StrengthSet = StrengthExercise['sets'][number];

/** Runs of alike sets in a row, as one set and how many times it's done. */
function groupSets(sets: StrengthSet[], alike: (a: StrengthSet, b: StrengthSet) => boolean) {
  const groups: { count: number; set: StrengthSet }[] = [];
  for (const set of sets) {
    const last = groups[groups.length - 1];
    if (last && alike(last.set, set)) last.count += 1;
    else groups.push({ count: 1, set });
  }
  return groups;
}

const sameLoad = (a: StrengthSet, b: StrengthSet) => a.reps === b.reps && a.weight === b.weight;

/** "3 × 10 @ 5 kg"; a bodyweight set has no weight. */
const loadLabel = (count: number, set: StrengthSet) =>
  `${count} × ${set.reps}${set.weight ? ` @ ${set.weight} kg` : ''}`;

/** An exercise's sets in one line, equal ones grouped: "2 × 10 @ 5 kg, 1 × 8 @ 6 kg". */
export function exerciseDetail(exercise: StrengthExercise): string {
  return groupSets(exercise.sets, sameLoad)
    .map(({ count, set }) => loadLabel(count, set))
    .join(', ');
}

/** An exercise's sets as the strength page lists them: each group's load, then its rest after a set. */
function setLines(exercise: StrengthExercise): { load: string; rest: string | null }[] {
  return groupSets(exercise.sets, (a, b) => sameLoad(a, b) && a.rest === b.rest).map(({ count, set }) => ({
    load: loadLabel(count, set) + (set.weight ? '' : ' · bodyweight'),
    rest: set.rest ? `${set.rest} s rest` : null,
  }));
}

/** What the strength page shows, from the server's reply. */
export interface StrengthView {
  weekLabel: string;
  dateLabel: string;
  weekdayLabel: string;
  title: string;
  /** "Strength · ~30 min". */
  meta: string;
  /** "Done", "Skipped", "On hold…" or "Not marked done"; null for a day still to come. */
  statusNote: string | null;
  why: string | null;
  exercises: { title: string; sets: { load: string; rest: string | null }[] }[];
  canSkip: boolean;
  canMarkDone: boolean;
}

const STATUS_NOTES: Partial<Record<StrengthDetailReply['status'], string>> = {
  done: 'Done',
  skipped: 'Skipped',
  onhold: 'On hold while your plan is paused',
  past: 'Not marked done',
};

export function strengthViewFromReply(reply: StrengthDetailReply): StrengthView {
  return {
    weekLabel: `Week ${reply.week.number}`,
    ...dayLabels(reply.date),
    title: reply.title,
    meta: `Strength · ~${reply.minutes} min`,
    statusNote: STATUS_NOTES[reply.status] ?? null,
    why: reply.why,
    exercises: reply.exercises.map((exercise) => ({ title: exercise.title, sets: setLines(exercise) })),
    canSkip: reply.canSkip,
    canMarkDone: reply.canMarkDone,
  };
}
