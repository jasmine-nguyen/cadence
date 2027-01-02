import { setStrengthGoal } from '@/api/server';
import { strengthGoalNote, strengthGoalRefusalMessage } from '@/features/plan/strengthDaysView';
import { useServerChange } from '@/features/useServerChange';
import type { StrengthGoal } from '@/state/strengthGoal';

/**
 * Plan's Strength goal: saves the goal, and on tone a weekly leg day where there's room (the server never moves her
 * strength days or changes her session length here, so a stale phone can't), then (whatever the outcome) reloads Today and calls `onChanged`. `setNote` gets the note on
 * what happens next: the screen's one `useTransientNote`.
 */
export function useStrengthGoal(onChanged: () => void, setNote: (note: string) => void) {
  const { run, busy } = useServerChange(onChanged);

  const change = async (goal: StrengthGoal) => {
    await run(
      async () => setNote(strengthGoalNote(await setStrengthGoal(goal))),
      strengthGoalRefusalMessage,
      "Couldn't change your strength goal. Try again.",
    );
  };

  return { change, busy };
}
