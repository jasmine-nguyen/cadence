import { displayTime } from './settings';

/** The nightly check runs at 10pm: one missed night plus slack before the last sync counts as out of date. */
export const WATCH_SYNC_FRESH_HOURS = 26;

export interface WatchSyncStatus {
  kind: 'fresh' | 'stale' | 'never' | 'sending';
  label: string;
  /** Out of date or never synced: Today's banner and Settings' gold dot. Never while `sending`. */
  warning: boolean;
}

/** The plan-build checklist's last line and Today's line right after a build share it, so they read the same. */
export const RUNS_ON_THEIR_WAY = 'Your runs are on their way to your COROS watch';

const HOUR_MS = 60 * 60 * 1000;

/** Calendar days from `then` to `now` in phone-local time (DST-safe). */
function daysBetween(then: Date, now: Date): number {
  const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  return Math.round((midnight(now) - midnight(then)) / (24 * HOUR_MS));
}

/**
 * The last watch sync (UTC ISO, null = never) as Today and Settings show it, in phone-local time. `pending` (the
 * server's `watchSyncPending`: a new plan's watch sync is still to come) reads `sending` in place of every other line.
 */
export function watchSyncStatus(syncedAt: string | null, now: Date, pending = false): WatchSyncStatus {
  if (pending) return { kind: 'sending', label: `${RUNS_ON_THEIR_WAY}…`, warning: false };
  if (syncedAt === null) return { kind: 'never', label: 'Not synced yet', warning: true };
  const then = new Date(syncedAt);
  const days = daysBetween(then, now);
  if (now.getTime() - then.getTime() <= WATCH_SYNC_FRESH_HOURS * HOUR_MS) {
    const time = displayTime(`${then.getHours()}:${then.getMinutes()}`);
    const when = days <= 0 ? 'today' : then.getHours() >= 18 ? 'last night' : 'yesterday';
    return { kind: 'fresh', label: `Synced ${when}, ${time}`, warning: false };
  }
  const label = days === 1 ? 'Last synced yesterday' : `Last synced ${days} days ago`;
  return { kind: 'stale', label, warning: true };
}
