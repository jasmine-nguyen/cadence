import { addableDays, addRunBody, noDayNote, retryOrNewRun } from '@/features/plan/addRunView';

describe('addRunBody', () => {
  it.each([
    // [case, length, amount, units, expected length fields]
    ['minutes go as they are', 'time', 30, 'mi', { minutes: 30 }],
    ['a distance in km goes as km', 'distance', 5, 'km', { distanceKm: 5 }],
    ['a distance in miles goes as km, 2 dp', 'distance', 2, 'mi', { distanceKm: 3.22 }],
  ] as const)('%s', (_case, length, amount, units, expected) => {
    expect(addRunBody('id-1', '2026-12-03', length, amount, units)).toEqual({
      id: 'id-1',
      date: '2026-12-03',
      ...expected,
    });
  });
});

describe('retryOrNewRun', () => {
  const failed = addRunBody('id-1', '2026-12-03', 'time', 30, 'km');
  it.each([
    // [case, the next try (made with a new id), the id sent]
    ['an identical retry keeps the failed id', addRunBody('id-2', '2026-12-03', 'time', 30, 'km'), 'id-1'],
    ['another day gets the new id', addRunBody('id-2', '2026-12-04', 'time', 30, 'km'), 'id-2'],
    ['other minutes get the new id', addRunBody('id-2', '2026-12-03', 'time', 45, 'km'), 'id-2'],
    ['a distance instead gets the new id', addRunBody('id-2', '2026-12-03', 'distance', 30, 'km'), 'id-2'],
  ] as const)('%s', (_case, next, id) => {
    expect(retryOrNewRun(failed, next)).toEqual({ ...next, id });
  });

  it('a first try sends the new id', () => {
    expect(retryOrNewRun(null, failed)).toBe(failed);
  });
});

describe('addableDays', () => {
  it.each([
    // [case, addFrom, today, firstPlanDay, lastPlanDay, expected days]
    [
      'before 10pm: tomorrow to a week ahead, across a month end',
      '2026-12-01',
      '2026-11-30',
      '2026-11-02',
      '2027-03-01',
      ['2026-12-01', '2026-12-02', '2026-12-03', '2026-12-04', '2026-12-05', '2026-12-06', '2026-12-07'],
    ],
    [
      'from 10pm: the day after tomorrow to a week ahead',
      '2026-12-03',
      '2026-12-01',
      '2026-11-02',
      '2027-03-01',
      ['2026-12-03', '2026-12-04', '2026-12-05', '2026-12-06', '2026-12-07', '2026-12-08'],
    ],
    [
      'a plan ending in 2 days: stops at its last day',
      '2026-12-01',
      '2026-11-30',
      '2026-11-02',
      '2026-12-02',
      ['2026-12-01', '2026-12-02'],
    ],
    [
      "a plan starting on Monday: starts at its first day (Plan doesn't show days before it)",
      '2026-12-01',
      '2026-11-30',
      '2026-12-07',
      '2027-03-01',
      ['2026-12-07'],
    ],
    ['a plan starting more than a week ahead: no day', '2026-12-01', '2026-11-30', '2026-12-14', '2027-03-01', []],
    ["a plan whose last day has gone by: no day", '2026-12-03', '2026-12-01', '2026-11-02', '2026-12-02', []],
  ])('%s', (_case, addFrom, today, firstPlanDay, lastPlanDay, expected) => {
    expect(addableDays(addFrom, today, firstPlanDay, lastPlanDay).map((d) => d.date)).toEqual(expected);
  });

  it('says why there is no day: the plan starts later, or has ended', () => {
    expect(noDayNote('2026-12-01', '2026-12-14')).toBe('Your plan starts on 14 Dec. You can add a run from a week before.');
    expect(noDayNote('2026-12-03', '2026-11-02')).toBe('Your plan has no days left to add a run to.');
  });

  it('labels each day with its weekday and date', () => {
    expect(addableDays('2026-12-03', '2026-12-01', '2026-11-02', '2027-03-01')[0]).toEqual({ date: '2026-12-03', label: 'Thu 3' });
  });
});
