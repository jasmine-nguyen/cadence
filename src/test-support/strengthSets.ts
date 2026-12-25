import type { StrengthExercise } from '@/api/server';

/** One GM2 set, as the server sends it (weight in kg, 0 = bodyweight; rest in seconds). */
export const strengthSet = (reps: number, weight: number, rest = 60): StrengthExercise['sets'][number] => ({
  reps, weight, mode: 1, rest,
});
