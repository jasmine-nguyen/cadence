import type { PaceChangeReply } from '@/api/server';
import { SHARED_REFUSALS } from '@/features/refusalMessages';
import { dayMonth, weekdayName } from '@/state/dates';
import { planPaceLine } from '@/state/planProgression';

/** Plan's note once a pace change has finished: the new pace from when, and any new goal date. No distances. */
export function paceChangeNote(change: PaceChangeReply): string {
  if (change.status !== 'done') return "Couldn't change your pace. Nothing was changed, so try again.";
  const from = change.fromDate ? ` from ${weekdayName(change.fromDate)} ${dayMonth(change.fromDate)}` : '';
  const parts = [`Your plan is now ${planPaceLine(change.progression, change.maxRunMin)}${from}.`];
  if (change.goalShiftDays && change.newTargetDate) {
    parts.push(`Goal date moved to ${weekdayName(change.newTargetDate)} ${dayMonth(change.newTargetDate)}.`);
  }
  parts.push('Strength days stay on their dates.');
  return parts.join(' ');
}

const REFUSALS: Record<string, string> = {
  plan_building: SHARED_REFUSALS.planBuilding.message,
  check_in_running: SHARED_REFUSALS.checkInRunning.message,
  adjusted_tonight: SHARED_REFUSALS.adjustedTonight.message,
  pace_change_running: SHARED_REFUSALS.paceChangeRunning.message,
  no_active_plan: 'Resume your plan first, then change its pace.',
  unchanged: 'That’s already your plan’s pace.',
  no_weeks_ahead: 'Your plan has no runs left after this week to re-plan.',
};

/** Why the server refused a pace change (its 409 `code`), in plain words. */
export function paceRefusalMessage(code: string | undefined): string {
  return (code && REFUSALS[code]) || "Your plan's pace can't be changed right now.";
}
