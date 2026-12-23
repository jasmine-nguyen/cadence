import { useCallback, useState } from 'react';
import { changePlanPace, fetchPaceChange, loginRefused, type PaceChangeReply } from '@/api/server';
import { paceChangeNote, paceRefusalMessage } from '@/features/plan/paceChangeView';
import { useFocusOrForegroundEffect } from '@/features/useFocusOrForegroundEffect';
import { usePolling } from '@/features/usePolling';
import { useServerChange } from '@/features/useServerChange';
import type { Progression } from '@/state/planProgression';
import { useStore } from '@/state/store';

/** Reads whether a pace change is running; `live` false drops a reply that lands too late. A failed read is let go. */
async function readRunning(live: () => boolean, follow: () => void) {
  try {
    const reply = await fetchPaceChange();
    if (live() && reply.status === 'running') follow();
  } catch {
    // Plan shows its own load error; the next focus, return to the front or start reads it again.
  }
}

/**
 * Plan's pace change: starts the coach's re-plan, then follows it every 2s (`adjusting`) until it's done or failed,
 * when it reloads Today and calls `onChanged`, and `setNote` gets what changed (the screen's one `useTransientNote`,
 * so the newest change's note wins). Whether one is running is read again
 * whenever Plan gains focus or the app returns to the front, and after every start (its reply may be lost after
 * the server started it), so a change started earlier, or one left after a failed progress read, is still
 * followed.
 */
export function usePaceChange(onChanged: () => void, setNote: (note: string | null) => void) {
  const { loadToday, signOut } = useStore();
  // A start changes only the worker's row: Today and Plan reload when it finishes, or at once if the start failed.
  const { run, busy } = useServerChange(onChanged, { reloadOn: 'failure' });
  const [adjusting, setAdjusting] = useState(false);

  useFocusOrForegroundEffect(
    useCallback(() => {
      let live = true;
      void readRunning(
        () => live,
        () => setAdjusting(true),
      );
      return () => {
        live = false;
      };
    }, []),
  );

  const finished = async (reply: PaceChangeReply) => {
    setAdjusting(false);
    setNote(paceChangeNote(reply));
    await loadToday();
    onChanged();
  };

  usePolling(
    adjusting,
    fetchPaceChange,
    (reply) => {
      if (reply.status !== 'running') void finished(reply);
    },
    async (e) => {
      setAdjusting(false);
      if (loginRefused(e)) await signOut();
      else onChanged(); // shows what the server holds; the next focus or return to the front follows it again
    },
  );

  const change = async (progression: Progression, maxRunMin: number | null) => {
    const ok = await run(
      async () => {
        await changePlanPace(progression, maxRunMin);
        setNote(null);
        setAdjusting(true);
      },
      (refusal) => paceRefusalMessage(refusal.code, refusal.availableFrom),
      "Couldn't change your plan's pace. Try again.",
    );
    // A failed start's reply may be lost after the server started it: follow it if it's running.
    if (!ok) {
      await readRunning(
        () => true,
        () => setAdjusting(true),
      );
    }
  };

  // Busy while starting and while the coach works: the pace pill is off for both.
  return { change, adjusting, busy: busy || adjusting };
}
