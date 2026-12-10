import { holdNextWeek } from '@/api/server';
import { holdWeekNote, holdWeekRefusalMessage } from '@/features/plan/holdWeekView';
import { useServerChange } from '@/features/useServerChange';

/**
 * Plan's "This is too much": holds next plan week at this week's level, then (whatever the outcome) reloads Today
 * and calls `onChanged`. `setNote` gets a note on what changed: the screen's one `useTransientNote`, so the newest
 * change's note wins.
 */
export function useHoldWeek(onChanged: () => void, setNote: (note: string) => void) {
  const { run, busy } = useServerChange(onChanged);

  const hold = async () => {
    await run(
      async () => setNote(holdWeekNote(await holdNextWeek())),
      (refusal) => holdWeekRefusalMessage(refusal.code),
      "Couldn't hold next week. Try again.",
    );
  };

  return { hold, busy };
}
