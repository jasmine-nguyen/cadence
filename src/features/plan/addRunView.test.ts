import { addableDays, addRunBody, addRunRefusedMessage, noDayNote, retryOrNewRun } from '@/features/plan/addRunView';

describe('addRunBody', () => {
  it.each([
    // [case, kind, length, amount, units, expected kind and length fields]
    ['minutes go as they are', 'run', 'time', 30, 'mi', { type: 'run', minutes: 30 }],
    ['a distance in km goes as km', 'run', 'distance', 5, 'km', { type: 'run', distanceKm: 5 }],
    ['a distance in miles goes as km, 2 dp', 'run', 'distance', 2, 'mi', { type: 'run', distanceKm: 3.22 }],
    ['a walk says so', 'walk', 'time', 45, 'km', { type: 'walk', minutes: 45 }],
  ] as const)('%s', (_case, kind, length, amount, units, expected) => {
    expect(addRunBody('id-1', '2026-12-03', kind, length, amount, units)).toEqual({
      id: 'id-1',
      date: '2026-12-03',
      ...expected,
    });
  });
});

describe('retryOrNewRun', () => {
  // The failed try may have saved with its reply lost: any retry keeps its id, so the server can't save a second run.
  const failed = addRunBody('id-1', '2026-12-03', 'run', 'time', 30, 'km');
  it.each([
    // [case, the next try (made with a new id)]
    ['an identical retry', addRunBody('id-2', '2026-12-03', 'run', 'time', 30, 'km')],
    ['another day', addRunBody('id-2', '2026-12-04', 'run', 'time', 30, 'km')],
    ['other minutes', addRunBody('id-2', '2026-12-03', 'run', 'time', 45, 'km')],
    ['a distance instead', addRunBody('id-2', '2026-12-03', 'run', 'distance', 30, 'km')],
    ['a walk instead', addRunBody('id-2', '2026-12-03', 'walk', 'time', 30, 'km')],
  ] as const)('%s keeps the failed id', (_case, next) => {
    expect(retryOrNewRun(failed, next)).toEqual({ ...next, id: 'id-1' });
  });

  it('a first try sends the new id', () => {
    expect(retryOrNewRun(null, failed)).toBe(failed);
  });

  it.each([
    // [case, the 409's code, the message]
    ['the earlier try saved', 'id already used for another run', "Your earlier try was saved, so this one wasn't. It's on your plan now."],
    ['the day is refused', "can't add a run that day", "That day can't take it. Pick another day."],
  ])('a refusal when %s says so', (_case, code, message) => {
    expect(addRunRefusedMessage(code)).toBe(message);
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
