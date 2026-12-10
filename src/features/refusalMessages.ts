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
} satisfies Record<string, RefusalText>;
