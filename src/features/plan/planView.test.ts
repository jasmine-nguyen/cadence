import { strengthSet } from '@/test-support/strengthSets';
import type { PlanReply, StrengthDay } from '@/api/server';
import { draggable, dropMove, onHoldDays, toPlanView, weekTabIndex } from '@/features/plan/planView';
import { ReplyDay, restDay as rest } from '@/test-support/planReply';
const run = (date: string, kind: 'run' | 'long', title: string, minutes: number, status: string, distanceKm: number | null = null): ReplyDay =>
  ({ date, kind, title, minutes, distanceKm, status, extras: [] }) as ReplyDay;

/** Mon 16 Nov start, 2 planned weeks; a resume pushed the last runs into a third week. Today is Wed 25 Nov. */
function reply(overrides: Partial<PlanReply> = {}): PlanReply {
  return {
    goalType: '5k',
    status: 'active',
    pausedOn: null,
    today: '2026-11-25',
    targetDate: '2026-12-06',
    pastTarget: false,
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
        run('2026-11-23', 'run', 'Easy run', 30, 'missed'), rest('2026-11-24'),
        run('2026-11-25', 'run', 'Easy run', 30, 'onhold'), rest('2026-11-26'), rest('2026-11-27'),
        run('2026-11-28', 'long', 'Long run', 40, 'done'), rest('2026-11-29'),
      ],
    };
    const view = toPlanView(reply({ status: 'paused', pausedOn: '2026-11-25', weeks: [base.weeks[0], week2] }), 'km');

    expect(view.weeks[1].days.filter((d) => d.type !== 'rest').map((d) => [d.status, d.meta])).toEqual([
      ['missed', 'missed'],
      ['onhold', 'on hold'],
      ['done', '40 min · done'],
    ]);
    expect(view.weeks[1].pips).toEqual(['upcoming', 'rest', 'upcoming', 'rest', 'rest', 'done', 'rest']);
    expect(view.weeks.map((w) => w.chip)).toEqual([undefined, 'goal']);
    expect(toPlanView(reply(), 'km').pausedOnLabel).toBeNull();
  });

  it('labels a run she skipped "skipped" and one she didn\'t do "missed"', () => {
    const base = reply();
    const week2 = {
      ...base.weeks[1],
      days: [
        run('2026-11-23', 'run', 'Easy run', 30, 'missed'), rest('2026-11-24'),
        run('2026-11-25', 'run', 'Easy run', 30, 'skipped'), rest('2026-11-26'), rest('2026-11-27'),
        run('2026-11-28', 'long', 'Long run', 40, 'upcoming'), rest('2026-11-29'),
      ],
    };
    const view = toPlanView(reply({ weeks: [base.weeks[0], week2] }), 'km');

    expect(view.weeks[1].days.filter((d) => d.type !== 'rest').map((d) => [d.status, d.meta])).toEqual([
      ['missed', 'missed'],
      ['skipped', 'skipped'],
      ['upcoming', '40 min'],
    ]);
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

  it('shows the goal date, says when her runs go past it, and shows nothing without one', () => {
    expect(toPlanView(reply(), 'km')).toMatchObject({ goalLabel: 'Goal · 6 Dec', pastTarget: false });
    expect(toPlanView(reply({ pastTarget: true }), 'km')).toMatchObject({ goalLabel: 'Goal · 6 Dec', pastTarget: true });
    expect(toPlanView(reply({ targetDate: null }), 'km')).toMatchObject({ goalLabel: null, pastTarget: false });
  });

  it('shows runs outside the plan on their day, with the id a tap opens (to do or done)', () => {
    const base = reply();
    const week3 = { ...base.weeks[2], days: [...base.weeks[2].days] };
    const added = { id: 'added-1', title: 'Added run', minutes: 45, distanceKm: null, status: 'upcoming' as const };
    week3.days[1] = { ...rest('2026-12-01'), extras: [added] }; // a rest day
    week3.days[2] = { ...run('2026-12-02', 'run', 'Easy run', 30, 'upcoming'), extras: [{ ...added, id: 'added-2' }] };
    week3.days[3] = {
      ...rest('2026-12-03'),
      extras: [{ id: 'stray', title: 'Outdoor run', minutes: 25, distanceKm: 3.2, status: 'done' }],
    };
    // Added by distance: 2 mi, saved as 3.22 km.
    week3.days[4] = { ...rest('2026-12-04'), extras: [{ ...added, id: 'added-3', minutes: null, distanceKm: 3.22 }] };
    // [A6] A walk she added on a rest day: the walk kind's row, still tappable, and no pip.
    week3.days[6] = { ...rest('2026-12-06'), extras: [{ ...added, id: 'walk-1', type: 'walk', title: 'Added walk' }] };
    const view = toPlanView(reply({ weeks: [base.weeks[0], base.weeks[1], week3] }), 'mi');

    expect(view.weeks[2].days[6]).toMatchObject({ type: 'walk', title: 'Added walk', addedRunId: 'walk-1' });
    expect(view.weeks[2].days.slice(1, 5)).toMatchObject([
      { type: 'run', title: 'Added run', meta: 'added · 45 min', status: 'upcoming', addedRunId: 'added-1' },
      { type: 'run', title: 'Easy run', meta: '30 min · + extra run', addedRunId: 'added-2' },
      { type: 'run', title: 'Outdoor run', meta: '2.0 mi · done', status: 'done', addedRunId: undefined, doneExtraId: 'stray' },
      { type: 'run', title: 'Added run', meta: 'added · 2.0 mi', addedRunId: 'added-3' },
    ]);
    // The pips still measure the plan itself.
    expect(view.weeks[2].pips).toEqual(['upcoming', 'rest', 'upcoming', 'rest', 'rest', 'goal', 'rest']);
  });

  it('writes a done run outside the plan like a done plan run when it has no distance', () => {
    // [A1] Both read "<minutes> · done", else "run · done".
    const base = reply();
    const week3 = { ...base.weeks[2], days: [...base.weeks[2].days] };
    const extra = { id: 'stray', title: 'Outdoor run', distanceKm: null, status: 'done' as const };
    week3.days[1] = { ...rest('2026-12-01'), extras: [{ ...extra, minutes: 25 }] };
    week3.days[3] = { ...rest('2026-12-03'), extras: [{ ...extra, id: 'stray-2', minutes: null }] };
    const view = toPlanView(reply({ weeks: [base.weeks[0], base.weeks[1], week3] }), 'mi');

    expect([view.weeks[2].days[1].meta, view.weeks[2].days[3].meta]).toEqual(['25 min · done', 'run · done']);
  });

  it("shows a strength day's title and exercise names on its day, and says when it has none or was skipped", () => {
    const base = reply();
    const week3 = { ...base.weeks[2], days: [...base.weeks[2].days] };
    const strength = (date: string, status: StrengthDay['status'], exercises: StrengthDay['exercises']) =>
      ({ ...rest(date), status, strength: { id: `s-${date}`, title: 'Legs and glutes', status, exercises } }) as ReplyDay;
    const set = strengthSet(10, 5);
    week3.days[1] = strength('2026-12-01', 'upcoming', [
      { id: 201, title: 'Jumping Jack', sets: [set] }, { id: 202, title: 'Barbell Back Squat', sets: [set] }]);
    week3.days[3] = strength('2026-12-03', 'upcoming', []);
    week3.days[4] = strength('2026-12-04', 'skipped', []);
    const view = toPlanView(reply({ weeks: [base.weeks[0], base.weeks[1], week3] }), 'km');

    expect(view.weeks[2].days.map((d) => d.strength)).toEqual([
      undefined,
      { id: 's-2026-12-01', title: 'Legs and glutes', meta: 'Jumping Jack, Barbell Back Squat', status: 'upcoming' },
      undefined,
      { id: 's-2026-12-03', title: 'Legs and glutes', meta: 'Strength · exercises not written yet', status: 'upcoming' },
      { id: 's-2026-12-04', title: 'Legs and glutes', meta: 'skipped', status: 'skipped' },
      undefined,
      undefined,
    ]);
    // Runs' pips and totals stay runs only.
    expect(view.weeks[2].pips).toEqual(['upcoming', 'rest', 'upcoming', 'rest', 'rest', 'goal', 'rest']);
  });

  it('offers Mark done only on a past strength day the server says she can still mark', () => {
    const base = reply();
    const week3 = { ...base.weeks[2], days: [...base.weeks[2].days] };
    const past = (date: string, canMarkDone: boolean) =>
      ({
        ...rest(date),
        status: 'done',
        strength: { id: `s-${date}`, title: 'Legs and glutes', status: 'past', exercises: [], canMarkDone },
      }) as ReplyDay;
    week3.days[1] = past('2026-12-01', true);
    week3.days[3] = past('2026-12-03', false);
    const view = toPlanView(reply({ weeks: [base.weeks[0], base.weeks[1], week3] }), 'km');

    expect([1, 3].map((i) => view.weeks[2].days[i].strength?.canMarkDone)).toEqual([true, false]);
  });

  it('keeps a strength day on Plan when she has added her own run on that day, or a plan run shares it', () => {
    // [A7] Adding a run (POST /workouts) doesn't check strength days, so a strength day can share its date.
    // [A8] A resume or check-in shift moves runs but not strength days, so a plan run can land on one too.
    const base = reply();
    const week3 = { ...base.weeks[2], days: [...base.weeks[2].days] };
    const legs = { id: 's-1', title: 'Legs and glutes', status: 'upcoming', exercises: [] };
    week3.days[3] = {
      ...rest('2026-12-03'),
      extras: [{ id: 'added', title: 'Added run', minutes: 20, distanceKm: null, status: 'upcoming' }],
      strength: legs,
    } as ReplyDay;
    week3.days[0] = { ...run('2026-11-30', 'run', 'Easy run', 30, 'upcoming'), id: 'mon', strength: legs } as ReplyDay;
    const view = toPlanView(reply({ weeks: [base.weeks[0], base.weeks[1], week3] }), 'km');

    expect(view.weeks[2].days[3]).toMatchObject({
      type: 'run', title: 'Added run', strength: { title: 'Legs and glutes', status: 'upcoming' },
    });
    expect(view.weeks[2].days[0]).toMatchObject({
      type: 'run', title: 'Easy run', meta: '30 min', strength: { title: 'Legs and glutes', status: 'upcoming' },
    });
    // The plan run still moves off the strength day.
    const days = view.weeks[2].days;
    expect(dropMove(days, 0, 1, '2026-11-30')).toEqual({ workoutId: 'mon', date: '2026-12-01' });
  });

  it('paused: lists her added runs still to do from today on, and puts only plan runs on hold', () => {
    // Paused from Wed 25 Nov (today). Added runs: Tue (yesterday, still planned), Wed (today, on a plan day),
    // Thu (a rest day), Fri (done: a stray run) and next Mon (week 3).
    const extra = (id: string, status: 'done' | 'today' | 'upcoming', minutes = 20) =>
      ({ id, title: 'Added run', minutes, distanceKm: null, status });
    const withExtra = (day: ReplyDay, ...extras: ReturnType<typeof extra>[]) => ({ ...day, extras }) as ReplyDay;
    const planRun = (date: string, id: string, status: string) => ({ ...run(date, 'run', 'Easy run', 30, status), id }) as ReplyDay;
    const base = reply();
    const week2 = {
      ...base.weeks[1],
      days: [
        planRun('2026-11-23', 'mon', 'done'), withExtra(rest('2026-11-24'), extra('tue', 'upcoming')),
        withExtra(planRun('2026-11-25', 'wed', 'onhold'), extra('wed-added', 'today')),
        withExtra(rest('2026-11-26'), extra('thu', 'upcoming', 25)),
        withExtra(rest('2026-11-27'), extra('fri', 'done')), planRun('2026-11-28', 'sat', 'onhold'), rest('2026-11-29'),
      ],
    };
    const week3 = { ...base.weeks[2], days: [withExtra(base.weeks[2].days[0], extra('next-mon', 'upcoming')), ...base.weeks[2].days.slice(1)] };
    const view = toPlanView(
      reply({ status: 'paused', pausedOn: '2026-11-25', weeks: [base.weeks[0], week2, week3] }),
      'km',
    );

    expect(view.addedRunsAhead).toEqual([
      { id: 'wed-added', weekday: 'WED', date: 25, title: 'Added run', meta: 'added · 20 min' },
      { id: 'thu', weekday: 'THU', date: 26, title: 'Added run', meta: 'added · 25 min' },
      { id: 'next-mon', weekday: 'MON', date: 30, title: 'Added run', meta: 'added · 20 min' },
    ]);
    // Thursday's added run is listed above, not on hold: a pause leaves it on the watch.
    expect(onHoldDays(view.weeks[1].days).map((d) => d.id)).toEqual(['wed', 'sat']);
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
          withId(run('2026-12-06', 'run', 'Easy run', 30, 'missed'), 'sun'),
        ],
      },
    ],
    earliestChangeDate: '2026-12-02',
  } as Partial<PlanReply>);

  it('sends the run id and new date for a move or swap, and nothing for a drop the server would refuse', () => {
    const view = toPlanView(week3Reply, 'km');
    const days = view.weeks[2].days;
    expect(view.earliestChangeDate).toBe('2026-12-02');
    expect(days.map((d) => [d.id, d.isoDate])).toEqual([
      ['mon', '2026-11-30'], ['tue', '2026-12-01'], ['wed', '2026-12-02'], [null, '2026-12-03'],
      [null, '2026-12-04'], ['sat', '2026-12-05'], ['sun', '2026-12-06'],
    ]);

    const cases: [string, number, number, string, { workoutId: string; date: string } | null][] = [
      // (case, from, to, earliestChangeDate, what the app sends)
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

  it("leaves days with a run she added out of the drag: they can't be picked up or dropped on", () => {
    const days = toPlanView(week3Reply, 'km').weeks[2].days.map((d) =>
      d.isoDate === '2026-12-03' || d.isoDate === '2026-12-05' ? { ...d, addedRunId: `added-${d.date}` } : d,
    );

    expect(draggable(days[5])).toBe(false); // a plan run with her added run that day: a tap opens the added run
    expect(dropMove(days, 5, 4, '2026-12-02')).toBeNull();
    expect(dropMove(days, 2, 3, '2026-12-02')).toBeNull(); // onto a rest day holding her added run
    expect(dropMove(days, 2, 4, '2026-12-02')).toEqual({ workoutId: 'wed', date: '2026-12-04' });
  });

  it("never picks up or drops onto a run she missed or skipped", () => {
    for (const status of ['missed', 'skipped'] as const) {
      const days = toPlanView(week3Reply, 'km').weeks[2].days.map((d) =>
        d.isoDate === '2026-12-06' ? { ...d, status } : d,
      );

      expect([status, draggable(days[6]), dropMove(days, 2, 6, '2026-12-02')]).toEqual([status, false, null]);
    }
  });

  it('never drops a run on a strength day', () => {
    const days = toPlanView(week3Reply, 'km').weeks[2].days.map((d) =>
      d.isoDate === '2026-12-03' ? { ...d, strength: { id: 's-1', title: 'Upper body and core', meta: '', status: 'upcoming' as const } } : d,
    );

    expect(dropMove(days, 2, 3, '2026-12-02')).toBeNull();
    expect(dropMove(days, 2, 4, '2026-12-02')).toEqual({ workoutId: 'wed', date: '2026-12-04' });
  });
});

describe('weekTabIndex', () => {
  it("finds the tab for Today's week number, past the plan's planned weeks too, and null for an unknown week", () => {
    // Weeks 1-3 (the plan planned 2; a resume pushed runs into week 3), in tabs 0-2.
    const { weeks } = toPlanView(reply(), 'km');
    const cases: [number, number | null][] = [
      [1, 0],
      [2, 1],
      [3, 2],
      [4, null],
      [0, null],
    ];
    for (const [weekNumber, tab] of cases) expect(weekTabIndex(weeks, weekNumber)).toBe(tab);
  });
});
