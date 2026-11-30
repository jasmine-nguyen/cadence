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
