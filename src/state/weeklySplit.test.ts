import { strengthDayChoices } from '@/state/weeklySplit';

// Strength-day choices always leave a rest day after her run days.
test.each([
  [1, ['0', '1', '2', '3', '4', '5']],
  [4, ['0', '1', '2']],
])('with %i run days she can pick %p strength days', (runDays, expected) => {
  expect(strengthDayChoices(runDays).map((c) => c.value)).toEqual(expected);
});
