import type { StrengthChange } from '@/api/server';
import { dayMonth, weekdayName } from '@/state/dates';
import { SHARED_REFUSALS } from '@/features/refusalMessages';

const days = (n: number) => `${n} strength ${n === 1 ? 'day' : 'days'}`;

/** Plan's note after she changes her strength days or session length, from the reply. */
export function strengthChangeNote(change: StrengthChange, sessionMinutes: number): string {
  const parts: string[] = [];
  const from = `${weekdayName(change.firstDay)} ${dayMonth(change.firstDay)}`;
  if (change.added > 0) parts.push(`${days(change.added)} added from ${from}.`);
  if (change.removed > 0) parts.push(`${days(change.removed)} removed.`);
  if (change.lengthChanged) parts.push(`Sessions are ${sessionMinutes} min from ${from}.`);
  if ((change.added > 0 || change.lengthChanged) && change.exercisesPending) {
    parts.push('Exercises arrive in a few minutes.');
  }
  if (!parts.length) parts.push('No change.');
  if (change.weeksShort > 0) parts.push('Some weeks had no free day for every strength day.');
  return parts.join(' ');
}

const REFUSALS: Record<string, string> = {
  plan_building: SHARED_REFUSALS.planBuilding.message,
  check_in_running: SHARED_REFUSALS.checkInRunning.message,
  no_active_plan: 'Resume your plan first, then change your strength days.',
  plan_changed: 'Your plan changed while saving. Nothing was saved, so try again.',
};

/** Why the server refused a strength days change (its 409 `code`), in plain words. */
export function strengthRefusalMessage(code: string | undefined): string {
  return (code && REFUSALS[code]) || "Your strength days can't be changed right now.";
}
