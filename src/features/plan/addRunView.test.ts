import { addableDays, addRunBody } from '@/features/plan/addRunView';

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

describe('addableDays', () => {
  it.each([
    // [case, addFrom, today, expected days]
    [
      'before 10pm: tomorrow to a week ahead, across a month end',
      '2026-12-01',
      '2026-11-30',
      ['2026-12-01', '2026-12-02', '2026-12-03', '2026-12-04', '2026-12-05', '2026-12-06', '2026-12-07'],
    ],
    [
      'from 10pm: the day after tomorrow to a week ahead',
      '2026-12-03',
      '2026-12-01',
      ['2026-12-03', '2026-12-04', '2026-12-05', '2026-12-06', '2026-12-07', '2026-12-08'],
    ],
  ])('%s', (_case, addFrom, today, expected) => {
    expect(addableDays(addFrom, today).map((d) => d.date)).toEqual(expected);
  });

  it('labels each day with its weekday and date', () => {
    expect(addableDays('2026-12-03', '2026-12-01')[0]).toEqual({ date: '2026-12-03', label: 'Thu 3' });
  });
});
