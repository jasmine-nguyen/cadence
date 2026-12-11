import { useCallback, useEffect, useRef, useState } from 'react';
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

export interface KeyedServerData<T> extends ServerData<T> {
  /** `data`, only when it was asked for the current key. */
  current: T | null;
}

/**
 * `useServerData` for a reply that depends on `key` (e.g. her picked answers): loads on focus and return to the
 * front, and again whenever `key` changes (compared with ===). `data` is the newest reply whatever it was asked for;
 * `current` only once it was asked for the current key, so a reply for an older key never shows as this one's.
 */
export function useServerDataFor<K, T>(key: K, load: (key: K) => Promise<T>): KeyedServerData<T> {
  const server = useServerData(async () => ({ key, value: await load(key) }));
  const loaded = useRef(key);
  const { reload } = server;
  useEffect(() => {
    if (loaded.current === key) return; // the focus load already asked for this key
    loaded.current = key;
    reload();
  }, [key, reload]);

  const tagged = server.data;
  return {
    data: tagged ? tagged.value : null,
    current: tagged && tagged.key === key ? tagged.value : null,
    error: server.error,
    reload,
  };
}
