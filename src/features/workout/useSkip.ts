import { useRef, useState } from 'react';
import { loginRefused, ServerError } from '@/api/server';
import { useStore } from '@/state/store';
import { SkipReason } from '@/state/types';

/**
 * The skip sheet's state and save, shared by a run's and a strength day's skip. `save` sends the skip (undefined for
 * a preview that saves nothing); `onSaved` runs once it's saved. A refused skip (409) shows `refusedMessage`, a
 * refused login signs out, and any other failure keeps the sheet open with its message. Closing the sheet after a
 * failure calls `onClosedAfterFailure`: the reply may be lost after the server saved the skip.
 */
export function useSkip(
  save: ((reason: SkipReason) => Promise<unknown>) | undefined,
  onSaved: () => void,
  refusedMessage: string,
  onClosedAfterFailure?: () => void,
) {
  const { signOut } = useStore();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const failed = useRef(false);

  const confirm = async (reason: SkipReason) => {
    if (save) {
      setBusy(true);
      setError(null);
      try {
        await save(reason);
      } catch (e) {
        setBusy(false);
        if (loginRefused(e)) {
          await signOut();
          return;
        }
        failed.current = true;
        const refused = e instanceof ServerError && e.status === 409;
        setError(refused ? refusedMessage : e instanceof Error ? e.message : String(e));
        return;
      }
      setBusy(false);
    }
    setOpen(false);
    onSaved();
  };

  const close = () => {
    setOpen(false);
    setError(null);
    if (failed.current) onClosedAfterFailure?.();
  };

  const show = () => {
    failed.current = false;
    setOpen(true);
  };

  return { open, show, close, confirm, busy, error };
}
