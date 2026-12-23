/**
 * Server refusals that more than one screen shows, worded once so Jas reads the
 * same words wherever they come up. Each screen keeps its own map for the rest.
 * Alerts use the message only.
 */
import { dayMonth } from '@/state/dates';

export interface RefusalText {
  title: string;
  message: string;
}

export const SHARED_REFUSALS = {
  planBuilding: {
    title: 'Hang tight',
    message: 'Your new plan is still being built. Try again once it’s ready.',
  },
  checkInRunning: {
    title: 'Your coach is adjusting your plan',
    message: 'Your coach is still adjusting your plan. Try again in a few minutes.',
  },
  adjustedTonight: {
    title: 'Your plan was just updated',
    message: 'Your plan was already changed today. Try again tomorrow.',
  },
  paceChangeRunning: {
    title: 'Your coach is changing your pace',
    message: 'Your coach is still changing your plan’s pace. Try again in a few minutes.',
  },
  planChanged: {
    title: 'Your plan changed',
    message: 'Your plan changed while saving. Nothing was saved, so try again.',
  },
} satisfies Record<string, RefusalText>;

/** The shared refusals by the server's 409 `code`, for screens that show the message only. */
const SHARED_MESSAGES_BY_CODE: Record<string, string> = {
  plan_building: SHARED_REFUSALS.planBuilding.message,
  check_in_running: SHARED_REFUSALS.checkInRunning.message,
  adjusted_tonight: SHARED_REFUSALS.adjustedTonight.message,
  pace_change_running: SHARED_REFUSALS.paceChangeRunning.message,
  plan_changed: SHARED_REFUSALS.planChanged.message,
};

/** The usage limits, as `backend/coach_limits.py` sets them: keep the two in step. */
export const LIMIT_NUMBERS = { planBuilds: 2, otherJobs: 4, rollingDays: 30 };

/** A usage limit's refusal by its 409 `code`, given the day it lifts (e.g. "14 Jan"). */
const LIMIT_REFUSALS: Record<string, (from: string) => RefusalText> = {
  plan_build_limit: (from) => ({
    title: 'Plan limit reached',
    message: `You've built ${LIMIT_NUMBERS.planBuilds} plans in the last ${LIMIT_NUMBERS.rollingDays} days. You can build another from ${from}.`,
  }),
  coach_job_limit: (from) => ({
    title: 'Coach limit reached',
    message: `You've asked your coach for ${LIMIT_NUMBERS.otherJobs} changes in the last ${LIMIT_NUMBERS.rollingDays} days. You can ask again from ${from}.`,
  }),
  monthly_limit: (from) => ({
    title: 'Monthly limit reached',
    message: `Cadence has reached its limit for this month. Try again from ${from}.`,
  }),
};

/** A usage limit's refusal (its 409 `code` and `availableFrom`, YYYY-MM-DD), or undefined for any other refusal. */
export function limitRefusal(code: string | undefined, availableFrom: string | undefined): RefusalText | undefined {
  const text = code ? LIMIT_REFUSALS[code] : undefined;
  return text && availableFrom ? text(dayMonth(availableFrom)) : undefined;
}

/**
 * A refusal's message from its 409 `code`: the screen's own wording, else the shared one, else a usage limit's
 * (with `availableFrom`), else `fallback`.
 */
export function refusalMessage(
  code: string | undefined,
  own: Record<string, string>,
  fallback: string,
  availableFrom?: string,
): string {
  return (
    (code && (own[code] ?? SHARED_MESSAGES_BY_CODE[code] ?? limitRefusal(code, availableFrom)?.message)) || fallback
  );
}
