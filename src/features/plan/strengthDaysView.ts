import type { StrengthChange } from '@/api/server';
import { weekdayDayMonth } from '@/state/dates';
import { LimitDetails, refusalMessage } from '@/features/refusalMessages';

const days = (n: number) => `${n} strength ${n === 1 ? 'day' : 'days'}`;

/** Plan's note after she changes her strength days or session length, from the reply. */
export function strengthChangeNote(change: StrengthChange, sessionMinutes: number): string {
  const parts: string[] = [];
  const from = weekdayDayMonth(change.firstDay);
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
  no_active_plan: 'Resume your plan first, then change your strength days.',
  gym_not_connected: 'Connect your Gym Monster in Settings → Connected accounts first.',
};

/** Why the server refused a strength days change (its 409 `code`, and `limitDetails` for a usage limit). */
export function strengthRefusalMessage(code: string | undefined, limitDetails?: LimitDetails): string {
  return refusalMessage(code, REFUSALS, "Your strength days can't be changed right now.", limitDetails);
}
