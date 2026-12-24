import type { HoldWeekReply } from '@/api/server';
import { watchUpdateWhen } from '@/features/plan/watchUpdate';
import { refusalMessage, type Refusal } from '@/features/refusalMessages';

/** The confirm before a hold: there's no undo in the app. */
export const HOLD_CONFIRM = { title: "Hold next week at this week's level?", action: 'Hold' };

/** Plan's note after "Ease next week only", from `POST /plan/hold-week`'s reply. */
export function holdWeekNote(reply: HoldWeekReply): string {
  const { shortened, alreadyHeld } = reply.holdWeek;
  if (alreadyHeld) return "Next week is already at this week's level. No change.";
  const runs = `${shortened} ${shortened === 1 ? 'run' : 'runs'}`;
  return `Next week is a hold week: ${runs} shortened. Your watch catches up ${watchUpdateWhen(reply.watchUpdate)}.`;
}

const REFUSALS: Record<string, string> = {
  no_active_plan: 'Resume your plan first.',
  last_week: "This is your plan's last week, so there's no next week to hold.",
  not_started: "Your plan hasn't started yet. Try again in its first week.",
  cant_hold: "Next week's runs can't be shortened enough to hold it at this week's level.",
};

/** Why the server refused to hold next week (its 409 `code`), in plain words. */
export function holdWeekRefusalMessage(refusal: Refusal): string {
  return refusalMessage(refusal, REFUSALS, "Next week can't be held right now.");
}
