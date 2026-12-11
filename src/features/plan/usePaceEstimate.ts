import { useEffect, useRef } from 'react';
import { fetchPaceEstimate } from '@/api/server';
import { useServerData } from '@/api/useServerData';
import { paceEstimateNote } from '@/features/plan/paceChangeView';
import type { Progression } from '@/state/planProgression';

/**
 * The pace sheet's goal-date line (`POST /plan/pace/estimate`): asked while the sheet is open, again for each picked
 * pace and on return to the front; only the newest reply shows (`useServerData`). Null while it loads, after a
 * failure, or on a plan without a goal date.
 */
export function usePaceEstimate(visible: boolean, progression: Progression): string | null {
  const key = visible ? progression : null;
  const estimate = useServerData(async () =>
    key === null ? null : { key, reply: await fetchPaceEstimate(key) },
  );

  const loaded = useRef(key);
  const { reload } = estimate;
  useEffect(() => {
    if (loaded.current === key) return; // the focus load already asked for this pace
    loaded.current = key;
    reload();
  }, [key, reload]);

  const data = estimate.data;
  if (key === null || estimate.error || !data || data.key !== key) return null;
  return paceEstimateNote(data.reply);
}
