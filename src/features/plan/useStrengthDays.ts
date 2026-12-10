import { setStrengthDays } from '@/api/server';
import { strengthChangeNote, strengthRefusalMessage } from '@/features/plan/strengthDaysView';
import { useServerChange } from '@/features/useServerChange';
import { useTransientNote } from '@/features/useTransientNote';

/**
 * Plan's Strength change: saves the strength days a week and session length, then (whatever the outcome) reloads
 * Today and calls `onChanged`. `note` says what changed; it clears when she leaves the screen or the app returns
 * from the background.
 */
export function useStrengthDays(onChanged: () => void) {
  const { run, busy } = useServerChange(onChanged);
  const [note, setNote] = useTransientNote();

  const change = async (strengthDays: number, sessionMinutes: number) => {
    await run(
      async () => {
        const reply = await setStrengthDays(strengthDays, sessionMinutes);
        setNote(strengthChangeNote(reply.strengthChange, reply.strengthSessionMinutes));
      },
      (refusal) => strengthRefusalMessage(refusal.code),
      "Couldn't change your strength days. Try again.",
    );
  };

  return { change, busy, note };
}
