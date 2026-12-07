import { useCallback, useState } from 'react';
import { useFocusOrForegroundEffect } from '@/features/useFocusOrForegroundEffect';

/**
 * A "what just happened" note (e.g. after a move: "Your watch updates tonight at 10pm."): kept through the reloads
 * the change itself starts, cleared when the screen gains or loses focus or the app comes back from the background,
 * so it never outlives the moment (days later it would still say "tonight"), even when its reply landed after she
 * left the screen.
 */
export function useTransientNote() {
  const [note, setNote] = useState<string | null>(null);
  useFocusOrForegroundEffect(
    useCallback(() => {
      setNote(null);
      return () => setNote(null);
    }, []),
  );
  return [note, setNote] as const;
}
