/**
 * "What matters most right now?" (how fast the plan ramps) and the run-length cap, for onboarding and the Plan
 * screen. The server checks the same values (`backend/plan_validation.py`'s `PROGRESSIONS` and
 * `RUN_CAP_MIN_RANGE`); change both together.
 */
export type Progression = 'habit' | 'balanced' | 'goal_date';

/** The pace when none is picked, and of plans made before it was asked. */
export const DEFAULT_PROGRESSION: Progression = 'balanced';

export const PROGRESSION_CHOICES: { value: Progression; title: string; subtitle: string }[] = [
  { value: 'habit', title: 'Go gently', subtitle: 'Showing up beats hitting the date' },
  { value: 'balanced', title: 'Balanced', subtitle: 'A steady build toward your goal' },
  { value: 'goal_date', title: 'Reach my goal by the date', subtitle: 'Builds as fast as is safe' },
];

const NO_CAP = 'none';

/** "My runs should never be longer than __ min": no limit, or 30–90 min. */
export const RUN_CAP_CHOICES: { value: string; label: string }[] = [
  { value: NO_CAP, label: 'No limit' },
  ...[30, 45, 60, 75, 90].map((min) => ({ value: String(min), label: String(min) })),
];

/** A cap choice's value as the minutes to send (null: no cap), and back. */
export function runCapFromChoice(value: string): number | null {
  return value === NO_CAP ? null : Number(value);
}

export function runCapChoice(maxRunMin: number | null | undefined): string {
  return maxRunMin == null ? NO_CAP : String(maxRunMin);
}

/** A pace's title as she picked it: "Go gently". */
export function progressionTitle(progression: Progression): string {
  return PROGRESSION_CHOICES.find((c) => c.value === progression)!.title;
}

/** The Plan screen's line for the plan's pace, with its cap when it has one. */
export function planPaceLine(progression: Progression, maxRunMin: number | null): string {
  const title = progressionTitle(progression);
  return maxRunMin == null ? title : `${title} · runs up to ${maxRunMin} min`;
}
