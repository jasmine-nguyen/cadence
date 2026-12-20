import { useEffect, useRef } from 'react';

const POLL_MS = 2000;

/**
 * While `active`, calls `request` every `intervalMs` (2s by default) and hands each reply to `onReply`. The next request waits for
 * the reply, so requests never overlap. A failed request goes to `onError` and ends the polling. Turning
 * `active` off or unmounting stops it, and a reply still in flight is then dropped.
 */
export function usePolling<T>(
  active: boolean,
  request: () => Promise<T>,
  onReply: (reply: T) => void,
  onError: (e: unknown) => void | Promise<void>,
  intervalMs = POLL_MS,
): void {
  // The latest callbacks, so a re-render doesn't restart the polling.
  const latest = useRef({ request, onReply, onError });
  latest.current = { request, onReply, onError };

  useEffect(() => {
    if (!active) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      let reply: T;
      try {
        reply = await latest.current.request();
      } catch (e) {
        if (!stopped) await latest.current.onError(e);
        return;
      }
      if (stopped) return;
      latest.current.onReply(reply);
      timer = setTimeout(tick, intervalMs);
    };
    timer = setTimeout(tick, intervalMs);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [active, intervalMs]);
}
