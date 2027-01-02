import type { StrengthDetailReply } from '@/api/server';
import { strengthSet } from './strengthSets';

/** Her leg day on Fri 25 Dec 2026 as `GET /workouts/{id}` sends it (today, not done yet); `extra` overrides. */
export const legDay = (extra: Partial<StrengthDetailReply> = {}): StrengthDetailReply => ({
  id: 'legs-1',
  title: 'Leg strength',
  status: 'today',
  date: '2026-12-25',
  week: { number: 2, total: 8 },
  minutes: 30,
  why: 'Strong legs make easy runs easier.',
  canSkip: true,
  canMarkDone: true,
  exercises: [
    { id: 201, title: 'Jumping Jack', sets: [strengthSet(20, 0, 0)] },
    { id: 202, title: 'Barbell Back Squat', sets: [strengthSet(10, 10, 90), strengthSet(10, 10, 90), strengthSet(10, 10, 120)] },
  ],
  ...extra,
});
