import type { StrengthChange } from '@/api/server';
import { dayMonth, weekdayName } from '@/state/dates';

const days = (n: number) => `${n} strength ${n === 1 ? 'day' : 'days'}`;

/** Plan's note after she changes her strength days, from the reply's `strengthChange`. */
export function strengthChangeNote(change: StrengthChange): string {
  const parts: string[] = [];
  if (change.added > 0) {
    parts.push(`${days(change.added)} added from ${weekdayName(change.firstDay)} ${dayMonth(change.firstDay)}.`);
    if (change.exercisesPending) parts.push('Exercises arrive in a few minutes.');
  }
  if (change.removed > 0) parts.push(`${days(change.removed)} removed.`);
  if (!parts.length) parts.push('No change.');
  if (change.weeksShort > 0) parts.push('Some weeks had no free day for every strength day.');
  return parts.join(' ');
}

const REFUSALS: Record<string, string> = {
  plan_building: 'Your new plan is still being built. Try again once it’s ready.',
  check_in_running: 'The coach is still adjusting your plan. Try again in a few minutes.',
  no_active_plan: 'Resume your plan first, then change your strength days.',
  plan_changed: 'Your plan changed while saving. Nothing was saved, so try again.',
};

/** Why the server refused a strength days change (its 409 `code`), in plain words. */
export function strengthRefusalMessage(code: string | undefined): string {
  return (code && REFUSALS[code]) || "Your strength days can't be changed right now.";
}
