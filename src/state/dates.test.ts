import { monthsBetween, monthWeeks } from '@/state/dates';

test('monthWeeks puts each day under its weekday, Monday first, blank outside the month', () => {
  const january = monthWeeks('2027-01-01'); // a Friday
  expect(january).toHaveLength(5);
  expect(january[0]).toEqual([null, null, null, null, '2027-01-01', '2027-01-02', '2027-01-03']);
  expect(january[4]).toEqual(['2027-01-25', '2027-01-26', '2027-01-27', '2027-01-28', '2027-01-29', '2027-01-30', '2027-01-31']);
  expect(monthWeeks('2027-02-01')).toHaveLength(4); // 28 days from a Monday
});

test('monthsBetween lists every month touched, across a year and a short February', () => {
  expect(monthsBetween('2026-12-26', '2027-03-01')).toEqual(['2026-12-01', '2027-01-01', '2027-02-01', '2027-03-01']);
});
