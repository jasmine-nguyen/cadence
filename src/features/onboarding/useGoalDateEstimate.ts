import { useEffect, useState } from 'react';
import { fetchGoalDateEstimate, ServerError } from '@/api/server';
import { useServerDataFor } from '@/api/useServerData';
import { estimateWithoutDate, goalDateInRange, goalDateNote } from '@/features/onboarding/goalDate';
import { planGenerationRequest } from '@/features/onboarding/planGeneration';
import { effectiveStartDay } from '@/features/onboarding/startDay';
import { useStore } from '@/state/store';
import type { OnboardingState } from '@/state/types';

/** The answers the estimate reads: a change to any of them asks again. */
const estimateAnswers = ({ background, goal }: OnboardingState) =>
  [background.ability, background.frequency, goal.type, goal.progression, goal.targetDate, goal.startDate].join('|');

/**
 * Step 3's goal-date estimate (`POST /plan/estimate`), loaded on focus and again whenever an answer it reads changes;
 * only the newest reply shows (`useServerDataFor`), and the note only once the reply matches her answers. A picked
 * date the server no longer takes (the plan's start has moved past it) is dropped, so the build isn't refused for
 * it. Her start day is set to the earliest the reply offers until she picks one still in range. `keep` hides the late-date note until the date or pace changes.
 */
export function useGoalDateEstimate() {
  const { onboarding, setOnboarding } = useStore();
  const answers = estimateAnswers(onboarding);
  const estimate = useServerDataFor(answers, async () => {
    const body = planGenerationRequest(onboarding);
    try {
      return { withoutDate: false, reply: await fetchGoalDateEstimate(body) };
    } catch (e) {
      // A 400 with a date is most likely a date now before the start: ask without it to learn the range.
      if (!(e instanceof ServerError && e.status === 400) || !body.goal.targetDate) throw e;
      return { withoutDate: true, reply: await estimateWithoutDate(body) };
    }
  });
  const { reload } = estimate;

  const reply = estimate.data?.reply ?? null;
  const targetDate = onboarding.goal.targetDate;
  useEffect(() => {
    if (reply && targetDate && !goalDateInRange(targetDate, reply)) {
      setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, targetDate: undefined } }));
    }
  }, [reply, targetDate, setOnboarding]);

  // Her start day is the one the Start row shows: the earliest until she picks, and back to it once hers has become
  // too early. Setting it asks again, so the goal dates and the estimate follow her start week.
  const startDate = onboarding.goal.startDate;
  useEffect(() => {
    if (!reply) return;
    const start = effectiveStartDay(startDate, reply);
    if (start !== startDate) setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, startDate: start } }));
  }, [reply, startDate, setOnboarding]);

  const keptKey = `${targetDate}|${onboarding.goal.progression}`;
  const [kept, setKept] = useState<string | null>(null);
  // A reply asked without her date doesn't match her answers.
  const current = estimate.current !== null && !estimate.current.withoutDate;
  const note = reply && current && kept !== keptKey ? goalDateNote(reply, targetDate) : null;

  return { reply, error: estimate.error, reload, note, keep: () => setKept(keptKey) };
}
