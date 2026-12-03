import { lastStartLabel, loggedToday, periodDayOptions } from '@/features/periodStarts';

// Thu 3 Dec 2026 is her today in these tests. Starts come from GET /period-starts, newest first.
const TODAY = '2026-12-03';

test('the fix-date sheet offers today and the 14 days before it, newest first, with day labels', () => {
  const options = periodDayOptions(TODAY);

  expect(options).toHaveLength(15);
  expect(options.slice(0, 4)).toEqual([
    { date: '2026-12-03', label: 'Today' },
    { date: '2026-12-02', label: 'Yesterday' },
    { date: '2026-12-01', label: 'Tue 1 Dec' },
    { date: '2026-11-30', label: 'Mon 30 Nov' },
  ]);
  expect(options[14]).toEqual({ date: '2026-11-19', label: 'Thu 19 Nov' });
});

test.each([
  ['no starts logged', [], false, null],
  ['her latest start is today', [{ id: 'a', date: '2026-12-03' }, { id: 'b', date: '2026-11-05' }], true, 'Today'],
  ['her latest start was earlier', [{ id: 'b', date: '2026-11-30' }, { id: 'c', date: '2026-11-02' }], false, 'Mon 30 Nov'],
])('with %s, "Period started today" and the last start row follow her latest start', (_case, starts, today, label) => {
  expect(loggedToday(starts, TODAY)).toBe(today);
  expect(lastStartLabel(starts, TODAY)).toBe(label);
});
