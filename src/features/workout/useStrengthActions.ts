import { markStrengthDone, skipStrengthDay } from '@/api/server';
import { useServerChange } from '@/features/useServerChange';
import { useStore } from '@/state/store';
import { SkipReason } from '@/state/types';
import { useSkip } from './useSkip';

/**
 * Skip and Mark done for a strength day (`id`; undefined: neither does anything), one save at a time (`busy`).
 * `skip` is the skip sheet's state; `onSkipped` runs once a skip is saved. Today reloads, then `onChanged` runs, after
 * any Mark done and after closing the sheet on a failed skip: either may have saved with its reply lost.
 */
export function useStrengthActions(id: string | undefined, onSkipped: () => void, onChanged?: () => void) {
  const { loadToday } = useStore();
  const { run, busy: markingDone } = useServerChange(onChanged);
  const skip = useSkip(
    id ? (reason: SkipReason) => skipStrengthDay(id, reason) : undefined,
    onSkipped,
    "This strength day can't be skipped any more",
    () => {
      void loadToday();
      onChanged?.();
    },
  );
  const busy = markingDone || skip.busy;
  const markDone = () => {
    if (!id || busy) return;
    void run(
      async () => {
        await markStrengthDone(id);
      },
      "This strength day can't be marked done any more.",
      "Couldn't mark it done. Try again.",
    );
  };
  return { skip, markDone, busy };
}
