import type { PlanReply } from '@/api/server';
import { stripWeeks } from '@/features/today/stripWeeks';
import { restDay, runDay, type ReplyDay } from '@/test-support/planReply';

type Counts = { workoutsDone?: number; workoutsTotal?: number };
const plan = (...weeks: [ReplyDay[], Counts][]) =>
  ({ weeks: weeks.map(([days, counts], i) => ({ number: i + 1, days, ...counts })) }) as unknown as PlanReply;
const view = { strip: [], weekNumber: 1, weekLabel: 'Week 1/2', progress: 0 };

test("shows another week's dots and ring exactly as the server sent them", () => {
  // The server's dots, even where the day's own status would suggest another (its rule decides, not the app's).
  const past = plan([[
    runDay('2026-12-14', { status: 'done', dot: 'done' }), runDay('2026-12-15', { status: 'missed', dot: null }),
    { ...restDay('2026-12-16'), dot: 'done' }, runDay('2026-12-17', { status: 'done', dot: 'done' }),
    runDay('2026-12-18', { status: 'skipped', dot: null }), restDay('2026-12-19'), restDay('2026-12-20'),
  ], { workoutsDone: 3, workoutsTotal: 4 }]);
  const [lastWeek, thisWeek] = stripWeeks(view, past, '2026-12-26');
  expect(lastWeek.days.map((day) => day.dot)).toEqual(['done', undefined, 'done', 'done', undefined, undefined, undefined]);
  // Two plan runs on one date count twice: the ring is the server's counts, not days with a run.
  expect(lastWeek.progress).toBeCloseTo(3 / 4);
  // This week isn't in the plan, but it's still there to come back to.
  expect(thisWeek).toMatchObject({ monday: '2026-12-21', label: 'Week 1/2' });

  const ahead = plan([[
    runDay('2026-12-31', { dot: 'scheduled' }), { ...restDay('2027-01-02'), dot: 'scheduled', dotFor: 'strength' }, restDay('2027-01-03'),
  ], { workoutsDone: 0, workoutsTotal: 1 }]);
  const next = stripWeeks(view, ahead, '2026-12-26')[1];
  // A mid-week start still shows all seven days.
  expect(next.days.map((day) => day.date)).toEqual([28, 29, 30, 31, 1, 2, 3]);
  expect(next.days.map((day) => day.dot)).toEqual([
    undefined, undefined, undefined, 'scheduled', undefined, 'scheduled', undefined,
  ]);
  expect(next.days[5].dotFor).toBe('strength');
  expect(next.progress).toBe(0);
});

test('an older server without dots or week counts gives no dots and an empty ring', () => {
  const older = plan([[runDay('2026-12-14', { status: 'done' }), runDay('2026-12-16'), restDay('2026-12-20')], {}]);
  const nextWeek = stripWeeks(view, older, '2026-12-10')[1];
  expect(nextWeek.monday).toBe('2026-12-14');
  expect(nextWeek.days.map((day) => day.dot)).toEqual(Array(7).fill(undefined));
  expect(nextWeek.progress).toBe(0);
});
