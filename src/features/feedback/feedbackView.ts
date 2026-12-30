import type { FeedbackNextUp } from '@/api/server';
import { calendarDay, WEEKDAY_NAMES } from '@/state/dates';
import type { EffortRating } from '@/state/types';

/** The COROS watch's five effort steps, in its order and wording, each with the emoji the sheet shows. */
export const EFFORT_OPTIONS: { value: EffortRating; emoji: string; label: string }[] = [
  { value: 'very_light', emoji: '😌', label: 'Very Light' },
  { value: 'light', emoji: '🙂', label: 'Light' },
  { value: 'moderate', emoji: '😐', label: 'Moderate' },
  { value: 'hard', emoji: '😣', label: 'Hard' },
  { value: 'max_effort', emoji: '🥵', label: 'Max Effort' },
];

/** The watch's label for a rating ("Max Effort"). */
export function effortLabel(rating: EffortRating): string {
  return EFFORT_OPTIONS.find((o) => o.value === rating)!.label;
}

/** Hard and Max Effort: the ratings the coach eases for. */
export function isHardEffort(rating: EffortRating): boolean {
  return rating === 'hard' || rating === 'max_effort';
}

function weekday(iso: string): string {
  return WEEKDAY_NAMES[calendarDay(iso).getDay()];
}

/** After saying something hurts. The plan check does the easing, so a run before it is hers to skip. */
export function hurtsCopy(nextUp: FeedbackNextUp | null): string {
  const easing = nextUp
    ? 'The next plan check will ease your hard and long runs for 3 days. If it still hurts before then, skip your run.'
    : 'Rest until it settles.';
  return `${easing} If it doesn't settle, see a doctor or physio.`;
}

/** The coach line after a save. Only Moderate names a day; the others wait for the plan check. */
export function savedCopy(rating: EffortRating, nextUp: FeedbackNextUp | null): string {
  if (isHardEffort(rating)) return 'Your coach will take that into account at the next plan check.';
  if (rating !== 'moderate') return 'Your coach will see this at the next plan check.';
  return nextUp
    ? `Your coach will keep ${weekday(nextUp.date)} at a similar effort.`
    : 'Your coach will keep a similar effort at the next plan check.';
}

/** The "Next up" card: "Next up · Friday" over "Easy run · ~30 min" (just the title without minutes). */
export function nextUpLabel(nextUp: FeedbackNextUp): { heading: string; detail: string } {
  return {
    heading: `Next up · ${weekday(nextUp.date)}`,
    detail: nextUp.minutes === null ? nextUp.title : `${nextUp.title} · ~${nextUp.minutes} min`,
  };
}
