import type { GoalDateEstimate, Me } from '@/api/server';

/**
 * A `POST /plan/estimate` reply for a plan starting Monday 4 Jan 2027, its latest goal date 26 weeks on, ready by
 * 14 Feb and fitting her date, overridden by the given fields.
 */
export function goalDateEstimateReply(overrides: Partial<GoalDateEstimate> = {}): GoalDateEstimate {
  return {
    startDate: '2027-01-04',
    latestTargetDate: '2027-07-04',
    readyBy: '2027-02-14',
    fits: true,
    weeksLate: 0,
    faster: null,
    ...overrides,
  };
}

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
    lthrBpm: null,
    maxHrBpm: null,
    ...settings,
  };
}
