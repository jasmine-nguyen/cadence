import { useCallback, useRef, useState } from 'react';
import { useFocusOrForegroundEffect } from '@/features/useFocusOrForegroundEffect';

export interface ServerData<T> {
  data: T | null;
  error: Error | null;
  loading: boolean;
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
  const [loading, setLoading] = useState(true);
  const active = useRef(true);

  const reload = useCallback(() => {
    setLoading(true);
    setError(null);
    loadRef.current().then(
      (result) => {
        if (!active.current) return;
        setData(result);
        setLoading(false);
      },
      (e: unknown) => {
        if (!active.current) return;
        setError(e instanceof Error ? e : new Error(String(e)));
        setLoading(false);
      },
    );
  }, []);

  useFocusOrForegroundEffect(
    useCallback(() => {
      active.current = true;
      reload();
      return () => {
        active.current = false;
      };
    }, [reload]),
  );

  return { data, error, loading, reload };
}
