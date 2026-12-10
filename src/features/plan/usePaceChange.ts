import { useEffect, useState } from 'react';
import { changePlanPace, fetchPaceChange, loginRefused, type PaceChangeReply } from '@/api/server';
import { paceChangeNote, paceRefusalMessage } from '@/features/plan/paceChangeView';
import { usePolling } from '@/features/usePolling';
import { useServerChange } from '@/features/useServerChange';
import { useTransientNote } from '@/features/useTransientNote';
import type { Progression } from '@/state/planProgression';
import { useStore } from '@/state/store';

/**
 * Plan's pace change: starts the coach's re-plan, then follows it every 2s (`adjusting`) until it's done or failed,
 * when it reloads Today and calls `onChanged`, and `note` says what changed. A change started earlier (another
 * visit, the app reopened) is picked up on mount. `note` clears when she leaves the screen or the app returns
 * from the background.
 */
export function usePaceChange(onChanged: () => void) {
  const { loadToday, signOut } = useStore();
  const { run, busy } = useServerChange(onChanged);
  const [note, setNote] = useTransientNote();
  const [adjusting, setAdjusting] = useState(false);

  useEffect(() => {
    let mounted = true;
    fetchPaceChange()
      .then((reply) => {
        if (mounted && reply.status === 'running') setAdjusting(true);
      })
      .catch(() => {}); // the Plan screen shows its own load error; nothing to follow
    return () => {
      mounted = false;
    };
  }, []);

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
      else onChanged(); // shows what the server holds; a tap again is refused while it still runs
    },
  );

  const change = async (progression: Progression, maxRunMin: number | null) => {
    await run(
      async () => {
        await changePlanPace(progression, maxRunMin);
        setNote(null);
        setAdjusting(true);
      },
      (refusal) => paceRefusalMessage(refusal.code),
      "Couldn't change your plan's pace. Try again.",
    );
  };

  return { change, adjusting, busy, note };
}
