import { useEffect, useState } from 'react';
import { fetchGoalEstimate, GoalEstimate } from '@/api/server';
import { calendarDay, dayFullMonth, dayMonth, isoDate, weekdayName } from '@/state/dates';
import type { Progression } from '@/state/planProgression';
import type { OnboardingState } from '@/state/types';
import { planGenerationRequest } from './planGeneration';

/** The Target date list's "Not set" value: the goal's standard length. */
export const NO_GOAL_DATE = 'none';

/**
 * Step 3's goal dates: "Not set", then each plan week's Sunday from the first (`startDate` is the plan's Monday)
 * to `lastDate`, e.g. "Sun 28 Feb · 14 weeks". Only "Not set" without the server's range.
 */
export function goalDateOptions(range: GoalEstimate | null): { value: string; label: string }[] {
  const options = [{ value: NO_GOAL_DATE, label: 'Not set' }];
  if (!range) return options;
  const start = calendarDay(range.startDate);
  for (let week = 1; ; week++) {
    const sunday = isoDate(new Date(start.getFullYear(), start.getMonth(), start.getDate() + week * 7 - 1));
    if (sunday > range.lastDate) return options;
    options.push({ value: sunday, label: `${weekdayName(sunday)} ${dayMonth(sunday)} · ${week} week${week === 1 ? '' : 's'}` });
  }
}

/**
 * The server's goal-date range for her step 3 answers, with when her pace would be ready for a picked date; asked
 * again when they change. Null until it arrives or when it fails (the list then offers only "Not set", and nothing
 * stops her building). Only the newest reply shows; while a newer one is on its way the range stays, without the
 * older answers' estimate. A stale picked date (the start moved on) still gets the range.
 */
export function useGoalEstimate(onboarding: OnboardingState): GoalEstimate | null {
  const [estimate, setEstimate] = useState<{ request: string; reply: GoalEstimate } | null>(null);
  const request = JSON.stringify(planGenerationRequest(onboarding));

  useEffect(() => {
    let current = true;
    fetchGoalEstimate(JSON.parse(request)).then(
      (reply) => {
        if (current) setEstimate({ request, reply });
      },
      () => {
        if (current) setEstimate(null);
      },
    );
    return () => {
      current = false;
    };
  }, [request]);

  if (!estimate) return null;
  const { reply } = estimate;
  return estimate.request === request ? reply : { startDate: reply.startDate, lastDate: reply.lastDate };
}

export interface EstimateWarning {
  text: string;
  /** The ready date to move her goal date to; null when too far to name one. */
  moveTo: string | null;
  fasterPace: Progression | null;
  smallerGoal: '5k' | 'habit' | null;
}

/**
 * Step 3's warning when her pace (`progression`) won't be ready by her picked date, with what can give; null when
 * it fits, no date is picked or there's no reply. A guide only: it never blocks the build.
 */
export function estimateWarning(reply: GoalEstimate | null, progression: Progression): EstimateWarning | null {
  if (!reply || (!reply.tooFar && !reply.weeksLate)) return null;
  const fasterPace = reply.fasterPace && reply.fasterPace !== progression ? reply.fasterPace : null;
  const smallerGoal = reply.smallerGoal ?? null;
  if (reply.tooFar || !reply.readyDate) {
    return { text: "At this pace you'd need more than 26 weeks to be ready.", moveTo: null, fasterPace, smallerGoal };
  }
  const weeks = `${reply.weeksLate} week${reply.weeksLate === 1 ? '' : 's'}`;
  return {
    text: `At this pace you'd be ready around ${dayFullMonth(reply.readyDate)}, ${weeks} after your goal date.`,
    moveTo: reply.readyDate,
    fasterPace,
    smallerGoal,
  };
}
