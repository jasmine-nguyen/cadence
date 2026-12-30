import { addPeriodStart, changePeriodStart, fetchPeriodStarts } from '@/api/server';
import { cycleRows, lastStartLabel,loggedToday, periodDayOptions, savePeriodPick, startToMove } from '@/features/periodStarts';

jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchPeriodStarts: jest.fn(),
  addPeriodStart: jest.fn(async () => {}),
  changePeriodStart: jest.fn(async () => {}),
}));
const mockFetchStarts = fetchPeriodStarts as jest.MockedFunction<typeof fetchPeriodStarts>;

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

// [A4] Across a year end and Melbourne's daylight-saving start (Sun 4 Oct 2026) every day appears once, labelled right.
test.each([
  ['2027-01-01', ['Today', 'Yesterday', 'Wed 30 Dec'], '2026-12-31', '2026-12-18'],
  ['2026-10-05', ['Today', 'Yesterday', 'Sat 3 Oct'], '2026-10-04', '2026-09-21'],
])('from %s the fix-date sheet still lists 15 days in a row', (today, firstLabels, yesterday, oldest) => {
  const options = periodDayOptions(today);

  expect(options.slice(0, 3).map((o) => o.label)).toEqual(firstLabels);
  expect(options[1].date).toBe(yesterday);
  expect(options[14].date).toBe(oldest);
  expect(new Set(options.map((o) => o.date)).size).toBe(15);
});

test.each([
  ['no starts logged', [], false, null],
  ['her latest start is today', [{ id: 'a', date: '2026-12-03' }, { id: 'b', date: '2026-11-05' }], true, 'Today'],
  ['her latest start was earlier', [{ id: 'b', date: '2026-11-30' }, { id: 'c', date: '2026-11-02' }], false, 'Mon 30 Nov'],
])('with %s, "Period started today" and the last start row follow her latest start', (_case, starts, today, label) => {
  expect(loggedToday(starts, TODAY)).toBe(today);
  expect(lastStartLabel(starts, TODAY)).toBe(label);
});

// A pick moves her latest start only when the sheet lists that day; an older one (last cycle's) stays and a new start is added.
test.each([
  ['no starts logged', [], null],
  ['her latest start is in the sheet', [{ id: 'a', date: '2026-11-30' }, { id: 'b', date: '2026-11-02' }], 'a'],
  ["her latest start is the sheet's oldest day", [{ id: 'a', date: '2026-11-19' }], 'a'],
  ['her latest start is older than the sheet', [{ id: 'b', date: '2026-11-05' }], null],
])('with %s, a picked day moves that start or adds a new one', (_case, starts, movedId) => {
  expect(startToMove(starts, TODAY)?.id ?? null).toBe(movedId);
});

// Settings → Cycle shows one way to log at a time; connected with nothing found, it offers to log here instead.
test.each<[string, 'app' | 'health', boolean | null, ReturnType<typeof cycleRows>]>([
  ['not connected to Health', 'app', null, 'byHand'],
  ['connected, before the first read', 'health', null, 'health'],
  ['connected, Health found starts', 'health', true, 'health'],
  ['connected, Health found nothing', 'health', false, 'healthEmpty'],
])('Cycle rows when %s', (_case, source, found, rows) => {
  expect(cycleRows(source, found)).toBe(rows);
});

// The screen's list can be out of date (a start saved with its reply lost, then a failed reload): a pick reads again.
test.each([
  ['the server has a start in the sheet the screen missed', [{ id: 'a', date: '2026-12-01' }], 'moved'],
  ['the server has none in the sheet', [{ id: 'b', date: '2026-11-05' }], 'added'],
])('a picked day when %s is %s', async (_case, starts, outcome) => {
  jest.clearAllMocks();
  mockFetchStarts.mockResolvedValueOnce({ starts, source: 'app' });

  await savePeriodPick('2026-12-02', TODAY);

  if (outcome === 'moved') expect(changePeriodStart).toHaveBeenCalledWith('a', '2026-12-02');
  else expect(addPeriodStart).toHaveBeenCalledWith('2026-12-02');
  expect(outcome === 'moved' ? addPeriodStart : changePeriodStart).not.toHaveBeenCalled();
});
