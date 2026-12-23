import type { LimitDetails } from '@/api/server';
import { refusalMessage } from './refusalMessages';

describe('refusalMessage', () => {
  it('explains each usage limit in plain words with the day it lifts, on any screen', () => {
    const cases: [string, LimitDetails, string][] = [
      [
        'plan_build_limit',
        { availableFrom: '2027-01-14', limit: 2, windowDays: 30 },
        "You've built 2 plans in the last 30 days. You can build another from 14 Jan.",
      ],
      [
        'coach_job_limit',
        { availableFrom: '2027-01-14', limit: 4, windowDays: 30 },
        "You've asked your coach for 4 changes in the last 30 days. You can ask again from 14 Jan.",
      ],
      [
        'monthly_limit',
        { availableFrom: '2027-02-01' },
        'Cadence has reached its limit for this month. Try again from 1 Feb.',
      ],
    ];
    for (const [code, limitDetails, expected] of cases) {
      expect(refusalMessage({ code, limitDetails }, {}, 'fallback')).toBe(expected);
    }
  });
});
