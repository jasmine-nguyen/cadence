import { displayTime } from './settings';

/** The nightly check runs at 10pm: one missed night plus slack before the last sync counts as out of date. */
export const WATCH_SYNC_FRESH_HOURS = 26;

export interface WatchSyncStatus {
  kind: 'fresh' | 'stale' | 'never' | 'sending';
  label: string;
}

const HOUR_MS = 60 * 60 * 1000;
/** A build ends before its watch sync: for this long after, a never-synced watch is "on its way", not an error. */
export const SENDING_AFTER_BUILD_MS = 5 * 60 * 1000;

/** Calendar days from `then` to `now` in phone-local time (DST-safe). */
function daysBetween(then: Date, now: Date): number {
  const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  return Math.round((midnight(now) - midnight(then)) / (24 * HOUR_MS));
}

/**
 * The last watch sync (UTC ISO, null = never) as Today and Settings show it, in phone-local time. `planBuiltAt`
 * (Today: when a build finished in this app session) makes a never-synced watch `sending` for SENDING_AFTER_BUILD_MS.
 */
export function watchSyncStatus(syncedAt: string | null, now: Date, planBuiltAt: Date | null = null): WatchSyncStatus {
  if (syncedAt === null) {
    const sending = planBuiltAt !== null && now.getTime() - planBuiltAt.getTime() < SENDING_AFTER_BUILD_MS;
    return sending
      ? { kind: 'sending', label: 'Sending to your COROS watch…' }
      : { kind: 'never', label: 'Not synced yet' };
  }
  const then = new Date(syncedAt);
  const days = daysBetween(then, now);
  if (now.getTime() - then.getTime() <= WATCH_SYNC_FRESH_HOURS * HOUR_MS) {
    const time = displayTime(`${then.getHours()}:${then.getMinutes()}`);
    const when = days <= 0 ? 'today' : then.getHours() >= 18 ? 'last night' : 'yesterday';
    return { kind: 'fresh', label: `Synced ${when}, ${time}` };
  }
  return { kind: 'stale', label: days === 1 ? 'Last synced yesterday' : `Last synced ${days} days ago` };
}
