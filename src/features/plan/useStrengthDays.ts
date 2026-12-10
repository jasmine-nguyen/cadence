import { setStrengthDays } from '@/api/server';
import { strengthChangeNote, strengthRefusalMessage } from '@/features/plan/strengthDaysView';
import { useServerChange } from '@/features/useServerChange';

/**
 * Plan's Strength days change: saves the new count, then (whatever the outcome) reloads Today and calls `onChanged`.
 * `setNote` gets a note on what changed: the screen's one `useTransientNote`, so the newest change's note wins.
 */
export function useStrengthDays(onChanged: () => void, setNote: (note: string) => void) {
  const { run, busy } = useServerChange(onChanged);

  const change = async (strengthDays: number) => {
    await run(
      async () => {
        const reply = await setStrengthDays(strengthDays);
        setNote(strengthChangeNote(reply.strengthChange));
      },
      (refusal) => strengthRefusalMessage(refusal.code),
      "Couldn't change your strength days. Try again.",
    );
  };

  return { change, busy };
}
