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

/** What the server's 409 says about a usage limit (`backend/coach_limits.py` holds the numbers). */
export interface LimitDetails {
  /** The day it lifts, YYYY-MM-DD. */
  availableFrom: string;
  /** Her own limits only: how many jobs in how many days. */
  limit?: number;
  windowDays?: number;
}

/** A usage limit's refusal by its 409 `code`, given the day it lifts (e.g. "14 Jan"). */
const LIMIT_REFUSALS: Record<string, (from: string, details: LimitDetails) => RefusalText> = {
  plan_build_limit: (from, { limit, windowDays }) => ({
    title: 'Plan limit reached',
    message: `You've built ${limit} plans in the last ${windowDays} days. You can build another from ${from}.`,
  }),
  coach_job_limit: (from, { limit, windowDays }) => ({
    title: 'Coach limit reached',
    message: `You've asked your coach for ${limit} changes in the last ${windowDays} days. You can ask again from ${from}.`,
  }),
  monthly_limit: (from) => ({
    title: 'Monthly limit reached',
    message: `Cadence has reached its limit for this month. Try again from ${from}.`,
  }),
};

/** A usage limit's refusal (its 409 `code` and details), or undefined for any other refusal. */
export function limitRefusal(code: string | undefined, details: LimitDetails | undefined): RefusalText | undefined {
  const text = code ? LIMIT_REFUSALS[code] : undefined;
  return text && details ? text(dayMonth(details.availableFrom), details) : undefined;
}

/**
 * A refusal's message from its 409 `code`: the screen's own wording, else the shared one, else a usage limit's
 * (with its `limitDetails`), else `fallback`.
 */
export function refusalMessage(
  code: string | undefined,
  own: Record<string, string>,
  fallback: string,
  limitDetails?: LimitDetails,
): string {
  return (
    (code && (own[code] ?? SHARED_MESSAGES_BY_CODE[code] ?? limitRefusal(code, limitDetails)?.message)) || fallback
  );
}
