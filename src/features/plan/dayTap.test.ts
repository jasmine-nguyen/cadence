import { dayTap } from '@/features/plan/dayTap';
import { PlanDay } from '@/state/types';

const runDay = (status: PlanDay['status'], extra: Partial<PlanDay> = {}): PlanDay => ({
  weekday: 'MON',
  date: 30,
  type: 'run',
  title: 'Easy run',
  meta: '30 min',
  status,
  id: 'w-1',
  ...extra,
});
const restDay = (extra: Partial<PlanDay> = {}): PlanDay => runDay('upcoming', { type: 'rest', title: '', meta: '', id: null, ...extra });
const legs = (markDoneId?: string): PlanDay['strength'] => ({ title: 'Legs', meta: '30 min', status: 'past', markDoneId });

describe('dayTap', () => {
  it.each([
    ['an upcoming run', runDay('upcoming'), { kind: 'run', id: 'w-1' }],
    ["today's run", runDay('today'), { kind: 'run', id: 'w-1' }],
    ['a missed run', runDay('missed'), { kind: 'run', id: 'w-1' }],
    ['a skipped run', runDay('skipped'), { kind: 'run', id: 'w-1' }],
    ['a done run (what she ran)', runDay('done'), { kind: 'activity', id: 'w-1' }],
    ['a plan run with a run she added', runDay('upcoming', { addedRunId: 'a-1' }), { kind: 'run', id: 'a-1' }],
    ['a rest day showing a run she added', restDay({ type: 'run', addedRunId: 'a-1' }), { kind: 'run', id: 'a-1' }],
    ['a rest day showing a done extra run', restDay({ type: 'run', status: 'done', doneExtraId: 'x-1' }), { kind: 'activity', id: 'x-1' }],
    ['a past strength day she can mark done', restDay({ strength: legs('s-1') }), { kind: 'markDone', id: 's-1', title: 'Legs' }],
    ['a run with a past strength day to mark done', runDay('done', { strength: legs('s-1') }), { kind: 'markDone', id: 's-1', title: 'Legs' }],
    ['a strength day she can no longer mark done', restDay({ strength: legs() }), null],
    ['a rest day', restDay(), null],
    ['no day', undefined, null],
  ] as const)('a tap on %s opens %p', (_case, day, opened) => {
    expect(dayTap(day)).toEqual(opened);
  });
});
