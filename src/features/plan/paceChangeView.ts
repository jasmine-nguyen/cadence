import type { PaceChangeReply, PaceEstimate } from '@/api/server';
import { LimitDetails, refusalMessage } from '@/features/refusalMessages';
import { weekdayDayMonth } from '@/state/dates';
import { planPaceLine } from '@/state/planProgression';

/** Plan's note once a pace change has finished: the new pace from when, and any new goal date. No distances. */
export function paceChangeNote(change: PaceChangeReply): string {
  if (change.status !== 'done') return "Couldn't change your pace. Nothing was changed, so try again.";
  const from = change.fromDate ? ` from ${weekdayDayMonth(change.fromDate)}` : '';
  const parts = [`Your plan is now ${planPaceLine(change.progression, change.maxRunMin)}${from}.`];
  if (change.newTargetDate) {
    parts.push(`Goal date moved to ${weekdayDayMonth(change.newTargetDate)}.`);
  }
  parts.push('Strength days stay on their dates.');
  return parts.join(' ');
}

/** The pace sheet's goal-date line for a picked pace, or null with no goal date. */
export function paceEstimateNote(estimate: PaceEstimate): string | null {
  if (!estimate.hasGoalDate) return null;
  if (estimate.fits) return 'Still on track for your goal date';
  const weeks = estimate.weeksLate;
  return `About ${weeks} ${weeks === 1 ? 'week' : 'weeks'} after your goal date`;
}

const REFUSALS: Record<string, string> = {
  no_active_plan: 'Resume your plan first, then change its pace.',
  unchanged: 'That’s already your plan’s pace.',
  no_weeks_ahead: 'Your plan has no runs left after this week to re-plan.',
};

/** Why the server refused a pace change (its 409 `code`, and `limitDetails` for a usage limit), in plain words. */
export function paceRefusalMessage(code: string | undefined, limitDetails?: LimitDetails): string {
  return refusalMessage(code, REFUSALS, "Your plan's pace can't be changed right now.", limitDetails);
}
