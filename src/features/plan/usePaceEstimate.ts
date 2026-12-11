import { fetchPaceEstimate } from '@/api/server';
import { useServerDataFor } from '@/api/useServerData';
import { paceEstimateNote } from '@/features/plan/paceChangeView';
import type { Progression } from '@/state/planProgression';

/**
 * The pace sheet's goal-date line (`POST /plan/pace/estimate`): asked while the sheet is open, again for each picked
 * pace and on return to the front; only the newest reply shows (`useServerDataFor`). Null while it loads, after a
 * failure, or on a plan without a goal date.
 */
export function usePaceEstimate(visible: boolean, progression: Progression): string | null {
  const estimate = useServerDataFor(visible ? progression : null, async (picked) =>
    picked === null ? null : fetchPaceEstimate(picked),
  );
  return estimate.error || !estimate.current ? null : paceEstimateNote(estimate.current);
}
