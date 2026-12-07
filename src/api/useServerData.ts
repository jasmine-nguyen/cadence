import { useCallback, useRef, useState } from 'react';
import { useFocusOrForegroundEffect } from '@/features/useFocusOrForegroundEffect';
import { useStore } from '@/state/store';
import { loginRefused } from './server';

export interface ServerData<T> {
  data: T | null;
  error: Error | null;
  reload: () => void;
}

/**
 * Loads a server reply each time the screen comes into focus or the app returns to the front.
 * `load` is kept in a ref, so an inline `() => fetchActivity(id)` doesn't refetch on every render.
 * Screens share this instead of each writing their own load/error code.
 */
export function useServerData<T>(load: () => Promise<T>): ServerData<T> {
  const loadRef = useRef(load);
  loadRef.current = load;
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const active = useRef(true);
  // Numbers each load: only the newest one's reply shows, so a slow reload started before a change can't put the old data back.
  const latest = useRef(0);
  const { signOut } = useStore();

  const reload = useCallback(() => {
    const n = ++latest.current;
    setError(null);
    loadRef.current().then(
      (result) => {
        if (!active.current || n !== latest.current) return;
        setData(result);
      },
      (e: unknown) => {
        // A refused login signs out even if she has left the screen.
        if (loginRefused(e)) {
          void signOut();
          return;
        }
        if (!active.current || n !== latest.current) return;
        setError(e instanceof Error ? e : new Error(String(e)));
      },
    );
  }, [signOut]);

  useFocusOrForegroundEffect(
    useCallback(() => {
      active.current = true;
      reload();
      return () => {
        active.current = false;
      };
    }, [reload]),
  );

  return { data, error, reload };
}
