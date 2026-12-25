import type { FeedbackNextUp } from '@/api/server';
import { calendarDay, WEEKDAY_NAMES } from '@/state/dates';
import type { FeltRating } from '@/state/types';

/** The saved screen's words for each rating ("You marked this one just right"). */
export const FELT_LABEL: Record<FeltRating, string> = { easy: 'easy', just_right: 'just right', hard: 'hard' };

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

/** The coach line after a save. Only "just right" names a day; the others wait for the plan check. */
export function savedCopy(felt: FeltRating, nextUp: FeedbackNextUp | null): string {
  if (felt === 'hard') return 'Your coach will take that into account at the next plan check.';
  if (felt === 'easy') return 'Your coach will see this at the next plan check.';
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
