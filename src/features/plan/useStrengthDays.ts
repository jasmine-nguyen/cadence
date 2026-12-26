import { fetchPlan, setStrengthDays } from '@/api/server';
import { ALREADY_HAS_STRENGTH, strengthChangeNote, strengthRefusalMessage } from '@/features/plan/strengthDaysView';
import { useServerChange } from '@/features/useServerChange';
import type { StrengthGoal } from '@/state/strengthGoal';

/**
 * Plan's Add strength: saves the strength days a week, session length and goal, then (whatever the outcome) reloads
 * Today and calls `onChanged`. `setNote` gets a note on what changed: the screen's one `useTransientNote`, so the
 * newest change's note wins. It re-reads the plan first: the server sets the days a week, so adding from a stale plan
 * (strength added on another phone) could remove days. Such a plan is left as it is.
 */
export function useStrengthDays(onChanged: () => void, setNote: (note: string) => void) {
  const { run, busy } = useServerChange(onChanged);

  const change = async (strengthDays: number, sessionMinutes: number, goal: StrengthGoal) => {
    await run(
      async () => {
        const plan = await fetchPlan();
        if (!('state' in plan) && plan.strengthDaysPerWeek > 0) {
          setNote(ALREADY_HAS_STRENGTH);
          return;
        }
        const reply = await setStrengthDays(strengthDays, sessionMinutes, goal);
        setNote(strengthChangeNote(reply.strengthChange, reply.strengthSessionMinutes));
      },
      strengthRefusalMessage,
      "Couldn't add your strength days. Try again.",
    );
  };

  return { change, busy };
}
