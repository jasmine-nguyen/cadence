import type { Me } from '@/api/server';

/** A `/me` reply with nothing saved yet, overridden by the given settings. */
export function meReply(settings: Partial<Me> = {}): Me {
  return {
    id: 'sub-1',
    email: 'jas@example.test',
    timezone: null,
    units: 'km',
    dailyReminder: false,
    reminderTime: null,
    shoeThresholdKm: null,
    age: null,
    weightKg: null,
    heightCm: null,
    sex: null,
    runningBackground: null,
    runsPerWeekNow: null,
    injuries: null,
    corosSyncedAt: null,
    ...settings,
  };
}
