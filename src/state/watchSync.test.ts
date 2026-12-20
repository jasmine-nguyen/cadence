import { watchSyncStatus } from '@/state/watchSync';

// Phone-local times, so the test reads the same in any time zone.
const local = (day: number, hour: number, minute = 0) => new Date(2026, 10, day, hour, minute);
const saved = (date: Date) => date.toISOString();

describe('the last watch sync shows as fresh, out of date or never on Today and Settings', () => {
  it.each<[string, string | null, Date, 'fresh' | 'stale' | 'never', string]>([
    ['synced earlier today', saved(local(30, 6, 15)), local(30, 9), 'fresh', 'Synced today, 6:15 AM'],
    ['synced at last night’s check', saved(local(29, 22, 4)), local(30, 7), 'fresh', 'Synced last night, 10:04 PM'],
    ['25h55m ago is still fresh', saved(local(29, 22, 4)), local(30, 23, 59), 'fresh', 'Synced last night, 10:04 PM'],
    // [A1] Exactly 26 hours is the last fresh moment.
    ['exactly 26h ago is still fresh', saved(local(29, 7)), local(30, 9), 'fresh', 'Synced yesterday, 7:00 AM'],
    // [A2] A daytime sync the day before (a plan build or resume) is "yesterday", not "last night".
    ['synced yesterday afternoon', saved(local(29, 15, 30)), local(30, 9), 'fresh', 'Synced yesterday, 3:30 PM'],
    ['26h01m ago is out of date', saved(local(29, 21, 0)), local(30, 23, 1), 'stale', 'Last synced yesterday'],
    ['a few days ago', saved(local(27, 22, 4)), local(30, 9), 'stale', 'Last synced 3 days ago'],
    ['never synced', null, local(30, 9), 'never', 'Not synced yet'],
  ])('%s', (_case, syncedAt, now, kind, label) => {
    expect(watchSyncStatus(syncedAt, now)).toEqual({ kind, label, warning: kind !== 'fresh' });
  });

  // A build ends done before its watch sync: while the server says it's still to come, every line reads as on its way.
  it.each<[string, string | null]>([
    ['never synced', null],
    ['out of date', saved(local(27, 22, 4))],
    ['synced earlier today', saved(local(30, 6, 15))],
  ])('%s with a new plan\'s sync pending', (_case, syncedAt) => {
    expect(watchSyncStatus(syncedAt, local(30, 9), true)).toEqual({
      kind: 'sending',
      label: 'Your runs are on their way to your COROS watch…',
      warning: false,
    });
  });
});
