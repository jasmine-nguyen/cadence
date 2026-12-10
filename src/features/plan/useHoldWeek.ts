import { holdNextWeek } from '@/api/server';
import { holdWeekNote, holdWeekRefusalMessage } from '@/features/plan/holdWeekView';
import { useServerChange } from '@/features/useServerChange';
import { useTransientNote } from '@/features/useTransientNote';

/**
 * Plan's "This is too much": holds next plan week at this week's level, then (whatever the outcome) reloads Today
 * and calls `onChanged`. `note` says what changed; it clears when she leaves the screen or the app returns from the
 * background.
 */
export function useHoldWeek(onChanged: () => void) {
  const { run, busy } = useServerChange(onChanged);
  const [note, setNote] = useTransientNote();

  const hold = async () => {
    await run(
      async () => setNote(holdWeekNote(await holdNextWeek())),
      (refusal) => holdWeekRefusalMessage(refusal.code),
      "Couldn't hold next week. Try again.",
    );
  };

  return { hold, busy, note };
}
