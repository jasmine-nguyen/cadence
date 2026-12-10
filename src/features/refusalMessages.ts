/**
 * Server refusals that more than one screen shows, worded once so Jas reads the
 * same words wherever they come up. Each screen keeps its own map for the rest.
 * Alerts use the message only.
 */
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

/** A refusal's message from its 409 `code`: the screen's own wording, else the shared one, else `fallback`. */
export function refusalMessage(
  code: string | undefined,
  own: Record<string, string>,
  fallback: string,
): string {
  return (code && (own[code] ?? SHARED_MESSAGES_BY_CODE[code])) || fallback;
}
