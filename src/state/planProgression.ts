/**
 * "What matters most right now?" (how fast the plan ramps) and the run-length cap, for onboarding and the Plan
 * screen. The server checks the same values (`backend/plan_validation.py`'s `PROGRESSIONS`, and the cap's 20–180
 * in `backend/plan_generation.py`); change both together.
 */
export type Progression = 'habit' | 'balanced' | 'goal_date';

export const PROGRESSION_CHOICES: { value: Progression; title: string; subtitle: string }[] = [
  { value: 'habit', title: 'Build the routine', subtitle: 'A gentle ramp. Showing up beats hitting the date.' },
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

/** The Plan screen's line for the plan's pace, with its cap when it has one. */
export function planPaceLine(progression: Progression, maxRunMin: number | null): string {
  const title = PROGRESSION_CHOICES.find((c) => c.value === progression)?.title ?? 'Balanced';
  return maxRunMin == null ? title : `${title} · runs up to ${maxRunMin} min`;
}
