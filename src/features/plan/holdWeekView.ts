import type { HoldWeekReply } from '@/api/server';
import { watchUpdateWhen } from '@/features/plan/watchUpdate';
import { SHARED_REFUSALS } from '@/features/refusalMessages';

/** The confirm before a hold: there's no undo in the app. */
export const HOLD_CONFIRM = { title: "Hold next week at this week's level?", action: 'Hold' };

/** Plan's note after "This is too much", from `POST /plan/hold-week`'s reply. */
export function holdWeekNote(reply: HoldWeekReply): string {
  const { shortened, alreadyHeld } = reply.holdWeek;
  if (alreadyHeld) return "Next week is already at this week's level. No change.";
  const runs = `${shortened} ${shortened === 1 ? 'run' : 'runs'}`;
  return `Next week is a hold week: ${runs} shortened. Your watch catches up ${watchUpdateWhen(reply.watchUpdate)}.`;
}

const REFUSALS: Record<string, string> = {
  plan_building: SHARED_REFUSALS.planBuilding.message,
  check_in_running: SHARED_REFUSALS.checkInRunning.message,
  plan_changed: SHARED_REFUSALS.planChanged.message,
  no_active_plan: 'Resume your plan first.',
  last_week: "This is your plan's last week, so there's no next week to hold.",
  not_started: "Your plan hasn't started yet. Try again in its first week.",
  cant_hold: "Next week's runs can't be shortened enough to hold it at this week's level.",
};

/** Why the server refused to hold next week (its 409 `code`), in plain words. */
export function holdWeekRefusalMessage(code: string | undefined): string {
  return (code && REFUSALS[code]) || "Next week can't be held right now.";
}
