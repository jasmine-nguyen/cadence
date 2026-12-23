import { setStrengthDays } from '@/api/server';
import { strengthChangeNote, strengthRefusalMessage } from '@/features/plan/strengthDaysView';
import { useServerChange } from '@/features/useServerChange';

/**
 * Plan's Strength change: saves the strength days a week and session length, then (whatever the outcome) reloads
 * Today and calls `onChanged`. `setNote` gets a note on what changed: the screen's one `useTransientNote`, so the
 * newest change's note wins.
 */
export function useStrengthDays(onChanged: () => void, setNote: (note: string) => void) {
  const { run, busy } = useServerChange(onChanged);

  const change = async (strengthDays: number, sessionMinutes: number) => {
    await run(
      async () => {
        const reply = await setStrengthDays(strengthDays, sessionMinutes);
        setNote(strengthChangeNote(reply.strengthChange, reply.strengthSessionMinutes));
      },
      (refusal) => strengthRefusalMessage(refusal.code, refusal.availableFrom),
      "Couldn't change your strength days. Try again.",
    );
  };

  return { change, busy };
}
