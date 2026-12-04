import type { ServerData } from './useServerData';

export type LoadState = 'loading' | 'error' | 'empty' | 'ready';

/**
 * Which view a server-backed screen shows. Data on hand wins (a failed reload keeps the stale
 * reply on screen); with no data, an error shows the error view, otherwise the spinner.
 */
export function serverLoadState<T>(
  result: Pick<ServerData<T>, 'data' | 'error'>,
  isEmpty?: (data: T) => boolean,
): LoadState {
  if (result.data !== null) return isEmpty?.(result.data) ? 'empty' : 'ready';
  return result.error ? 'error' : 'loading';
}

/** True when the screen still shows data but the latest reload failed: warn above the stale data. */
export function reloadFailed<T>(result: Pick<ServerData<T>, 'data' | 'error'>): boolean {
  return result.data !== null && result.error !== null;
}

/** True when any of a screen's loads failed with nothing on screen: one banner covers them all. */
export function anyFirstLoadFailed(results: Pick<ServerData<unknown>, 'data' | 'error'>[]): boolean {
  return results.some((r) => serverLoadState(r) === 'error');
}
