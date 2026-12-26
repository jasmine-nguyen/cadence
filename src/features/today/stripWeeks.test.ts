import type { PlanReply } from '@/api/server';
import { stripWeeks } from '@/features/today/stripWeeks';
import { restDay, type ReplyDay } from '@/test-support/planReply';

const run = (date: string, status: ReplyDay['status']): ReplyDay => ({ ...restDay(date), id: date, kind: 'run', status });
const strength = (date: string, status: 'done' | 'past' | 'upcoming'): ReplyDay => ({
  ...restDay(date), strength: { id: date, title: 'Legs', status, exercises: [] },
});
const plan = (...weeks: ReplyDay[][]) =>
  ({ weeks: weeks.map((days, i) => ({ number: i + 1, days })) }) as unknown as PlanReply;
const view = { strip: [], weekLabel: 'Week 1/2', progress: 0 };

test("dots another week's days as this week's: done, still to come, else none", () => {
  const past = plan([
    run('2026-12-14', 'done'), run('2026-12-15', 'missed'), strength('2026-12-16', 'done'),
    strength('2026-12-17', 'past'), run('2026-12-18', 'skipped'), restDay('2026-12-19'), restDay('2026-12-20'),
  ]);
  const [lastWeek, thisWeek] = stripWeeks(view, past, '2026-12-26');
  expect(lastWeek.days.map((day) => day.dot)).toEqual(['done', undefined, 'done', undefined, undefined, undefined, undefined]);
  expect(lastWeek.progress).toBeCloseTo(1 / 3);
  // This week isn't in the plan, but it's still there to come back to.
  expect(thisWeek).toMatchObject({ monday: '2026-12-21', label: 'Week 1/2' });

  const ahead = plan([run('2026-12-31', 'upcoming'), strength('2027-01-02', 'upcoming'), restDay('2027-01-03')]);
  const next = stripWeeks(view, ahead, '2026-12-26')[1];
  // A mid-week start still shows all seven days.
  expect(next.days.map((day) => day.date)).toEqual([28, 29, 30, 31, 1, 2, 3]);
  expect(next.days.map((day) => day.dot)).toEqual([
    undefined, undefined, undefined, 'scheduled', undefined, 'scheduled', undefined,
  ]);
});
