import type { StrengthChange } from '@/api/server';
import { weekdayDayMonth } from '@/state/dates';
import { refusalMessage, type Refusal } from '@/features/refusalMessages';

const days = (n: number) => `${n} strength ${n === 1 ? 'day' : 'days'}`;

/** Plan's note when the plan turns out to have strength days already: nothing was saved. */
export const ALREADY_HAS_STRENGTH = 'Your plan already has strength days. No change.';

/** Plan's note after she adds strength days, from the reply. */
export function strengthChangeNote(change: StrengthChange, sessionMinutes: number): string {
  const parts: string[] = [];
  const from = weekdayDayMonth(change.firstDay);
  if (change.added > 0) parts.push(`${days(change.added)} added from ${from}.`);
  if (change.lengthChanged) parts.push(`Sessions are ${sessionMinutes} min from ${from}.`);
  if ((change.added > 0 || change.lengthChanged) && change.exercisesPending) {
    parts.push('Exercises arrive in a few minutes.');
  }
  if (!parts.length) parts.push('No change.');
  if (change.weeksShort > 0) parts.push('Some weeks had no free day for every strength day.');
  return parts.join(' ');
}

const REFUSALS: Record<string, string> = {
  no_active_plan: 'Resume your plan first, then add strength days.',
  gym_not_connected: 'Connect your Gym Monster in Settings → Connected accounts first.',
};

/** Why the server refused to add strength days (its 409). */
export function strengthRefusalMessage(refusal: Refusal): string {
  return refusalMessage(refusal, REFUSALS, "Strength days can't be added right now.");
}
