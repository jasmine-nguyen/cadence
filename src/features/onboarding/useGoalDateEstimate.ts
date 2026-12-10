import { useEffect, useRef, useState } from 'react';
import { fetchGoalDateEstimate, ServerError } from '@/api/server';
import { useServerData } from '@/api/useServerData';
import { goalDateInRange, goalDateNote } from '@/features/onboarding/goalDate';
import { planGenerationRequest } from '@/features/onboarding/planGeneration';
import { useStore } from '@/state/store';
import type { OnboardingState } from '@/state/types';

/** The answers the estimate reads: a change to any of them asks again. */
const estimateAnswers = ({ background, goal }: OnboardingState) =>
  [background.ability, background.frequency, goal.type, goal.progression, goal.targetDate].join('|');

/**
 * Step 3's goal-date estimate (`POST /plan/estimate`), loaded on focus and again whenever an answer it reads changes;
 * only the newest reply shows (`useServerData`), and the note only once the reply matches her answers. A picked
 * date the server no longer takes (the plan's start has moved past it) is dropped, so the build isn't refused for
 * it. `keep` hides the late-date note until the date or pace changes.
 */
export function useGoalDateEstimate() {
  const { onboarding, setOnboarding } = useStore();
  const answers = estimateAnswers(onboarding);
  const estimate = useServerData(async () => {
    const body = planGenerationRequest(onboarding);
    try {
      return { answers, reply: await fetchGoalDateEstimate(body) };
    } catch (e) {
      // A 400 with a date is most likely a date now before the start: ask without it to learn the range.
      if (!(e instanceof ServerError && e.status === 400) || !body.goal.targetDate) throw e;
      return { answers: null, reply: await fetchGoalDateEstimate({ ...body, goal: { ...body.goal, targetDate: null } }) };
    }
  });

  const loaded = useRef(answers);
  const { reload } = estimate;
  useEffect(() => {
    if (loaded.current === answers) return; // the focus load already asked with these answers
    loaded.current = answers;
    reload();
  }, [answers, reload]);

  const reply = estimate.data?.reply ?? null;
  const targetDate = onboarding.goal.targetDate;
  useEffect(() => {
    if (reply && targetDate && !goalDateInRange(targetDate, reply)) {
      setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, targetDate: undefined } }));
    }
  }, [reply, targetDate, setOnboarding]);

  const keptKey = `${targetDate}|${onboarding.goal.progression}`;
  const [kept, setKept] = useState<string | null>(null);
  const current = estimate.data?.answers === answers;
  const note = reply && current && kept !== keptKey ? goalDateNote(reply, targetDate) : null;

  return { reply, error: estimate.error, reload, note, keep: () => setKept(keptKey) };
}
