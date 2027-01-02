/**
 * What she wants from strength (onboarding's strength step, Plan's Add strength and Strength goal sheets). The backend
 * checks the same values (`STRENGTH_GOALS` in `backend/weekly_split.py`); change both together.
 */
export type StrengthGoal = 'running' | 'tone';

export const DEFAULT_STRENGTH_GOAL: StrengthGoal = 'running';

export const STRENGTH_GOAL_CHOICES: { value: StrengthGoal; title: string; subtitle: string }[] = [
  { value: 'running', title: 'Support my running', subtitle: 'Strong legs and core to keep you running well' },
  { value: 'tone', title: 'Tone without bulk', subtitle: 'Defined muscles, with sets kept steady so change is slow' },
];

/** A strength goal's title as she picked it (e.g. "Tone without bulk"). */
export function strengthGoalTitle(goal: StrengthGoal): string {
  return STRENGTH_GOAL_CHOICES.find((choice) => choice.value === goal)?.title ?? '';
}
