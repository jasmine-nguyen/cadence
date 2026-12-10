import { useEffect, useState } from 'react';
import { fetchGoalEstimate, GoalEstimate } from '@/api/server';
import { calendarDay, dayMonth, isoDate, weekdayName } from '@/state/dates';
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
 * The server's goal-date range for her step 3 answers, asked again when they change; null until it arrives or
 * when it fails (the list then offers only "Not set", and nothing stops her building). Only the newest reply shows.
 * The picked date isn't sent: it doesn't change the range, and a stale one (the start moved on) would refuse it.
 */
export function useGoalEstimate(onboarding: OnboardingState): GoalEstimate | null {
  const [estimate, setEstimate] = useState<GoalEstimate | null>(null);
  const request = JSON.stringify(planGenerationRequest({ ...onboarding, goal: { ...onboarding.goal, targetDate: undefined } }));

  useEffect(() => {
    let current = true;
    fetchGoalEstimate(JSON.parse(request)).then(
      (reply) => {
        if (current) setEstimate(reply);
      },
      () => {
        if (current) setEstimate(null);
      },
    );
    return () => {
      current = false;
    };
  }, [request]);

  return estimate;
}
