import { effectiveStartDay, startDayChoices, weekOneNote } from '@/features/onboarding/startDay';
import { weekdayDayMonth } from '@/state/dates';
import { goalDateEstimateReply as estimate } from '@/test-support/server';

// The sheet offers every day from the earliest the server takes to the latest, in order, both ends included.
test('startDayChoices lists every day from the earliest to the latest', () => {
  const choices = startDayChoices('2026-12-22', '2027-01-18');
  expect(choices).toHaveLength(28);
  expect(choices.slice(0, 7)).toEqual([
    '2026-12-22',
    '2026-12-23',
    '2026-12-24',
    '2026-12-25',
    '2026-12-26',
    '2026-12-27',
    '2026-12-28',
  ]);
  expect(choices[choices.length - 1]).toBe('2027-01-18');
});

// Each day reads as weekday, day and month; a mid-week start says which days week 1 has, a Monday says nothing.
test.each([
  ['2026-12-22', 'Tue 22 Dec', 'Week 1 is Tue–Sun'],
  ['2026-12-24', 'Thu 24 Dec', 'Week 1 is Thu–Sun'],
  ['2026-12-27', 'Sun 27 Dec', 'Week 1 is just Sunday'],
  ['2026-12-28', 'Mon 28 Dec', null],
])('a start on %s reads %s with note %s', (day, label, note) => {
  expect(weekdayDayMonth(day)).toBe(label);
  expect(weekOneNote(day)).toBe(note);
});

// With nothing picked, or a picked day the server no longer offers, the start is the earliest day; else her pick.
test.each([
  ['nothing picked', undefined, '2026-12-22'],
  ['a day in range', '2026-12-30', '2026-12-30'],
  ['the last day offered', '2027-01-18', '2027-01-18'],
  ['a day that has become too early', '2026-12-21', '2026-12-22'],
  ['a day past the latest', '2027-01-19', '2026-12-22'],
])('effectiveStartDay with %s', (_case, picked, expected) => {
  const reply = estimate({ earliestStartDate: '2026-12-22', latestStartDate: '2027-01-18', firstDay: '2026-12-22' });
  expect(effectiveStartDay(picked, reply)).toBe(expected);
});
