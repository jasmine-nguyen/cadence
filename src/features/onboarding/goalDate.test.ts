import type { GoalDateEstimate } from '@/api/server';
import { goalDateInRange, goalDateNote, sundayChoices } from '@/features/onboarding/goalDate';

// POST /plan/estimate's reply for a plan starting Monday 4 Jan 2027, its latest goal date 26 weeks on.
const estimate = (overrides: Partial<GoalDateEstimate>): GoalDateEstimate => ({
  startDate: '2027-01-04',
  latestTargetDate: '2027-07-04',
  readyBy: '2027-02-14',
  fits: true,
  weeksLate: 0,
  faster: null,
  ...overrides,
});

// With no date, or a date the pace makes, step 3 shows nothing extra.
test.each([
  ['no date picked', estimate({}), undefined],
  ['no date picked (null)', estimate({}), null],
  ['a date the pace makes', estimate({ readyBy: '2027-02-14', fits: true }), '2027-02-21'],
])('goalDateNote shows nothing with %s', (_case, reply, targetDate) => {
  expect(goalDateNote(reply, targetDate)).toBeNull();
});

// Too late: the message says when she'd be ready and by how much, and offers only the choices that can help:
// Move the date (when there's a ready date within 26 weeks), Go faster (when a quicker pace is earlier), Keep the date.
test.each([
  [
    '3 weeks late with a quicker pace',
    estimate({
      readyBy: '2027-03-14',
      fits: false,
      weeksLate: 3,
      faster: { progression: 'balanced', readyBy: '2027-02-28', fits: false },
    }),
    "At this pace you'd be ready around 14 Mar, 3 weeks after your goal date.",
    ['move', 'faster', 'keep'],
  ],
  [
    '1 week late with no quicker pace',
    estimate({ readyBy: '2027-02-28', fits: false, weeksLate: 1, faster: null }),
    "At this pace you'd be ready around 28 Feb, 1 week after your goal date.",
    ['move', 'keep'],
  ],
])('goalDateNote when %s', (_case, reply, message, kinds) => {
  const note = goalDateNote(reply, '2027-02-21');
  expect(note?.message).toBe(message);
  expect(note?.options.map((option) => option.kind)).toEqual(kinds);
});

// Not ready within 26 weeks at this pace: there's no date to move to, so only Go faster and Keep the date.
test('goalDateNote past 26 weeks offers no move', () => {
  const note = goalDateNote(
    estimate({
      readyBy: null,
      fits: false,
      weeksLate: 0,
      faster: { progression: 'goal_date', readyBy: '2027-06-27', fits: false },
    }),
    '2027-02-21',
  );
  expect(note?.message).toContain('26 weeks');
  expect(note?.options.map((option) => option.kind)).toEqual(['faster', 'keep']);
});

// [A6] Each choice says what it does: Move names the ready date, Go faster names the quicker pace she'd switch to.
test.each([
  ['balanced', 'Go faster: Balanced'],
  ['goal_date', 'Go faster: Reach my goal by the date'],
] as const)('goalDateNote labels Go faster with the %s pace', (progression, fasterLabel) => {
  const note = goalDateNote(
    estimate({ readyBy: '2027-03-14', fits: false, weeksLate: 3, faster: { progression, readyBy: '2027-02-21', fits: true } }),
    '2027-02-21',
  );
  expect(note?.options.map((option) => option.label)).toEqual([
    'Move the date to 14 Mar',
    fasterLabel,
    'Keep the date',
  ]);
});

// The sheet offers every Sunday from the plan's first week's to the latest goal date the server takes.
test('sundayChoices runs from the first week to the latest date', () => {
  const sundays = sundayChoices('2027-01-04', '2027-07-04');
  expect(sundays[0]).toBe('2027-01-10');
  expect(sundays[sundays.length - 1]).toBe('2027-07-04');
  expect(sundays).toHaveLength(26);
});

// A picked date the plan's start has moved past (or past the latest) is dropped before the build.
test.each([
  ['before the start', '2027-01-03', false],
  ['the first Sunday', '2027-01-10', true],
  ['the latest date', '2027-07-04', true],
  ['past the latest', '2027-07-11', false],
])('goalDateInRange for a date %s', (_case, date, inRange) => {
  expect(goalDateInRange(date, estimate({}))).toBe(inRange);
});
