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
  planChanged: {
    title: 'Your plan changed',
    message: 'Your plan changed while saving. Nothing was saved, so try again.',
  },
} satisfies Record<string, RefusalText>;
