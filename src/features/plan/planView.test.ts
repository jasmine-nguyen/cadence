import type { PlanReply } from '@/api/server';
import { dropMove, toPlanView } from '@/features/plan/planView';

type ReplyDay = PlanReply['weeks'][number]['days'][number];

const rest = (date: string): ReplyDay => ({ date, kind: 'rest', title: null, minutes: null, distanceKm: null, status: 'upcoming' });
const run = (date: string, kind: 'run' | 'long', title: string, minutes: number, status: string, distanceKm: number | null = null): ReplyDay =>
  ({ date, kind, title, minutes, distanceKm, status }) as ReplyDay;

/** Mon 16 Nov start, 2 planned weeks; a resume pushed the last runs into a third week. Today is Wed 25 Nov. */
function reply(overrides: Partial<PlanReply> = {}): PlanReply {
  return {
    goalType: '5k',
    status: 'active',
    pausedOn: null,
    today: '2026-11-25',
    currentWeek: 2,
    totals: { weeksDone: 1, weeksTotal: 2, sessionsDone: 4, sessionsTotal: 9, minutesDone: 125, minutesPlanned: 300 },
    weeks: [
      {
        number: 1, title: 'Ease back in', phase: 'walk_run', deload: false,
        days: [
          run('2026-11-16', 'run', 'Walk-run', 25, 'done', 2.1), rest('2026-11-17'),
          run('2026-11-18', 'run', 'Walk-run', 30, 'done', 2.5), rest('2026-11-19'), rest('2026-11-20'),
          run('2026-11-21', 'long', 'Long walk-run', 40, 'done', 3.4), rest('2026-11-22'),
        ],
      },
      {
        number: 2, title: 'Build the base', phase: 'build', deload: false,
        days: [
          run('2026-11-23', 'run', 'Easy run', 30, 'done', 2.4), rest('2026-11-24'),
          run('2026-11-25', 'run', 'Easy run', 30, 'today'), rest('2026-11-26'), rest('2026-11-27'),
          run('2026-11-28', 'long', 'Long run', 40, 'upcoming'), rest('2026-11-29'),
        ],
      },
      {
        number: 3, title: null, phase: null, deload: false,
        days: [
          run('2026-11-30', 'run', 'Easy run', 30, 'upcoming'), rest('2026-12-01'),
          run('2026-12-02', 'run', 'Easy run', 30, 'upcoming'), rest('2026-12-03'), rest('2026-12-04'),
          run('2026-12-05', 'long', 'Run 5K', 45, 'upcoming'), rest('2026-12-06'),
        ],
      },
    ],
    ...overrides,
  } as PlanReply;
}

describe('toPlanView', () => {
  it("turns the server's plan into the Plan tab's weeks, day rows, pips, chips and tiles", () => {
    const view = toPlanView(reply(), 'km');

    expect(view.goalTitle).toBe('Run 5K continuously');
    expect(view.paused).toBe(false);
    expect(view.currentWeekIndex).toBe(1);
    expect(view.tiles).toMatchObject({
      sessions: { done: 4, total: 9 },
      minutes: { done: 125, total: 300 },
    });

    // Weeks follow the reply's weeks, even past weeksTotal after a resume: the last one is the goal week.
    expect(view.weeks.map((w) => [w.index, w.chip])).toEqual([[1, undefined], [2, 'inprogress'], [3, 'goal']]);
    expect(view.weeks.slice(0, 2).map((w) => w.title)).toEqual(['Ease back in', 'Build the base']);
    expect(view.weeks.map((w) => w.pips)).toEqual([
      ['done', 'rest', 'done', 'rest', 'rest', 'done', 'rest'],
      ['done', 'rest', 'today', 'rest', 'rest', 'upcoming', 'rest'],
      ['upcoming', 'rest', 'upcoming', 'rest', 'rest', 'goal', 'rest'],
    ]);

    expect(view.weeks[1].days).toMatchObject([
      { weekday: 'MON', date: 23, type: 'run', title: 'Easy run', meta: '2.4 km · done', status: 'done' },
      { weekday: 'TUE', date: 24, type: 'rest' },
      { weekday: 'WED', date: 25, type: 'run', title: 'Easy run', meta: '30 min', status: 'today' },
      { weekday: 'THU', date: 26, type: 'rest' },
      { weekday: 'FRI', date: 27, type: 'rest' },
      { weekday: 'SAT', date: 28, type: 'long', title: 'Long run', meta: '40 min', status: 'upcoming' },
      { weekday: 'SUN', date: 29, type: 'rest' },
    ]);
    expect(view.weeks[2].days[0]).toMatchObject({ weekday: 'MON', date: 30 });
  });

  it('marks missed and on-hold runs, a done run without a distance, and a finished goal run', () => {
    // [A4] Paused from Wed 25 Nov: no week is "in progress"; the final run done shows a tick, not a trophy.
    const base = reply();
    const week2 = {
      ...base.weeks[1],
      days: [
        run('2026-11-23', 'run', 'Easy run', 30, 'skipped'), rest('2026-11-24'),
        run('2026-11-25', 'run', 'Easy run', 30, 'onhold'), rest('2026-11-26'), rest('2026-11-27'),
        run('2026-11-28', 'long', 'Long run', 40, 'done'), rest('2026-11-29'),
      ],
    };
    const view = toPlanView(reply({ status: 'paused', pausedOn: '2026-11-25', weeks: [base.weeks[0], week2] }), 'km');

    expect(view.weeks[1].days.filter((d) => d.type !== 'rest').map((d) => [d.status, d.meta])).toEqual([
      ['skipped', 'missed'],
      ['onhold', 'on hold'],
      ['done', '40 min · done'],
    ]);
    expect(view.weeks[1].pips).toEqual(['upcoming', 'rest', 'upcoming', 'rest', 'rest', 'done', 'rest']);
    expect(view.weeks.map((w) => w.chip)).toEqual([undefined, 'goal']);
    expect(toPlanView(reply(), 'km').pausedOnLabel).toBeNull();
  });

  it("writes a done day's distance in miles, and a done day without one by its minutes", () => {
    const base = reply();
    const week2 = { ...base.weeks[1], days: [...base.weeks[1].days] };
    week2.days[5] = run('2026-11-28', 'long', 'Long run', 40, 'done');
    // a done day with neither distance nor minutes still never says "mi"
    week2.days[2] = { ...run('2026-11-25', 'run', 'Easy run', 0, 'done'), minutes: null };
    const view = toPlanView(reply({ weeks: [base.weeks[0], week2] }), 'mi');

    expect(view.weeks[1].days.filter((d) => d.status === 'done').map((d) => d.meta)).toEqual([
      '1.5 mi · done',
      'run · done',
      '40 min · done',
    ]);
  });

  it('shows a server pause with the day it started', () => {
    const view = toPlanView(reply({ status: 'paused', pausedOn: '2026-11-25' }), 'km');

    expect(view.paused).toBe(true);
    expect(view.pausedOnLabel).toBe('25 Nov');
  });
});

describe('dropMove', () => {
  // Week 3 (Mon 30 Nov - Sun 6 Dec), today Tue 1 Dec: Mon done, Tue today (on the watch), Wed and Sat planned,
  // Sun a missed run. Each run day carries its workout id; rest days have none.
  const withId = (day: ReplyDay, id: string | null) => ({ ...day, id }) as ReplyDay;
  const week3Reply = reply({
    today: '2026-12-01',
    currentWeek: 3,
    weeks: [
      ...reply().weeks.slice(0, 2),
      {
        number: 3, title: null, phase: null, deload: false,
        days: [
          withId(run('2026-11-30', 'run', 'Easy run', 30, 'done', 2.4), 'mon'),
          withId(run('2026-12-01', 'run', 'Easy run', 30, 'today'), 'tue'),
          withId(run('2026-12-02', 'run', 'Easy run', 30, 'upcoming'), 'wed'),
          withId(rest('2026-12-03'), null),
          withId(rest('2026-12-04'), null),
          withId(run('2026-12-05', 'long', 'Long run', 45, 'upcoming'), 'sat'),
          withId(run('2026-12-06', 'run', 'Easy run', 30, 'skipped'), 'sun'),
        ],
      },
    ],
    earliestMoveDate: '2026-12-02',
  } as Partial<PlanReply>);

  it('sends the run id and new date for a move or swap, and nothing for a drop the server would refuse', () => {
    const view = toPlanView(week3Reply, 'km');
    const days = view.weeks[2].days;
    expect(view.earliestMoveDate).toBe('2026-12-02');
    expect(days.map((d) => [d.id, d.isoDate])).toEqual([
      ['mon', '2026-11-30'], ['tue', '2026-12-01'], ['wed', '2026-12-02'], [null, '2026-12-03'],
      [null, '2026-12-04'], ['sat', '2026-12-05'], ['sun', '2026-12-06'],
    ]);

    const cases: [string, number, number, string, { workoutId: string; date: string } | null][] = [
      // (case, from, to, earliestMoveDate, what the app sends)
      ['a move to a rest day', 2, 3, '2026-12-02', { workoutId: 'wed', date: '2026-12-03' }],
      ['a swap with another planned run', 2, 5, '2026-12-02', { workoutId: 'wed', date: '2026-12-05' }],
      ["today's run to a free later day", 1, 4, '2026-12-02', { workoutId: 'tue', date: '2026-12-04' }],
      ['the same row', 2, 2, '2026-12-02', null],
      ['a rest day', 3, 4, '2026-12-02', null],
      ['a done run', 0, 3, '2026-12-02', null],
      ['onto a done day', 5, 0, '2026-12-02', null],
      ['onto a missed day', 2, 6, '2026-12-02', null],
      ['onto today', 5, 1, '2026-12-02', null],
      ['onto tomorrow after 10pm', 5, 2, '2026-12-03', null],
      ['a swap putting a run back on a day the watch already has', 1, 5, '2026-12-02', null],
    ];
    for (const [name, from, to, earliest, expected] of cases) {
      expect([name, dropMove(days, from, to, earliest)]).toEqual([name, expected]);
    }
  });
});
