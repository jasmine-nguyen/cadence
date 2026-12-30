import { AppState } from 'react-native';
import { act } from 'react-test-renderer';
import { fetchPeriodStarts, PeriodStartsReply, syncHealthPeriodStarts } from '@/api/server';
import { useHealthPeriodSync } from '@/features/useHealthPeriodSync';
import { readMenstrualFlow, type MenstrualFlowSample } from '@/health/periodHealth';
import { addIsoDays, isoDate } from '@/state/dates';
import { mockAppStateChanges } from '@/test-support/appState';
import { renderHook } from '@/test-support/hooks';
import { pending } from '@/test-support/pending';

jest.mock('@/health/periodHealth', () => ({
  requestPeriodAccess: jest.fn(async () => {}),
  readMenstrualFlow: jest.fn(async () => []),
}));
jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchPeriodStarts: jest.fn(),
  syncHealthPeriodStarts: jest.fn(async () => {}),
}));
const mockRead = jest.mocked(readMenstrualFlow);
const mockFetchStarts = jest.mocked(fetchPeriodStarts);
const mockSync = jest.mocked(syncHealthPeriodStarts);

/** Her local day `daysAgo` days before today, as an ISO date (well inside the year the sync sends). */
const dayAgo = (daysAgo: number) => addIsoDays(isoDate(new Date()), -daysAgo);

const reply = (source: PeriodStartsReply['source']): PeriodStartsReply => ({ starts: [], source });

beforeEach(() => {
  jest.clearAllMocks();
  AppState.currentState = 'active';
});

test('while Health is connected, opening the app and each return to the front send her Health starts', async () => {
  const appState = mockAppStateChanges();
  try {
    mockFetchStarts.mockResolvedValue(reply('health'));
    mockRead.mockResolvedValue([
      { day: dayAgo(40), flow: 'medium', cycleStart: true },
      { day: dayAgo(39), flow: 'heavy', cycleStart: false },
      { day: dayAgo(12), flow: 'light', cycleStart: false },
      { day: dayAgo(11), flow: 'medium', cycleStart: false },
    ]);
    const { result } = await renderHook(() => useHealthPeriodSync());

    expect(mockSync.mock.calls).toEqual([[[dayAgo(12), dayAgo(40)]]]);
    expect(result.current.found).toBe(true);

    await appState.send('background');
    await appState.send('active');
    expect(mockSync).toHaveBeenCalledTimes(2);
  } finally {
    appState.restore();
  }
});

test.each<[string, PeriodStartsReply['source'], boolean | null]>([
  // Refused permission looks just like no data: sending an empty list could delete her dates.
  ['connected but Health returns nothing: nothing is sent and the screen can say nothing was found', 'health', false],
  ['not connected: Health is never read', 'app', null],
])('%s', async (_case, source, found) => {
  mockFetchStarts.mockResolvedValue(reply(source));
  mockRead.mockResolvedValue([]);
  const { result } = await renderHook(() => useHealthPeriodSync());

  expect(mockSync).not.toHaveBeenCalled();
  if (source === 'app') expect(mockRead).not.toHaveBeenCalled();
  expect(result.current.found).toBe(found);
});

// [A6] reads 45 days before the year so a period crossing its edge keeps its first day; sends only the year's starts.
test('the sync reads Health from 410 days back and sends only starts from the last 365 days', async () => {
  mockFetchStarts.mockResolvedValue(reply('health'));
  mockRead.mockResolvedValue([
    { day: dayAgo(380), flow: 'medium', cycleStart: true },
    { day: dayAgo(365), flow: 'medium', cycleStart: true },
  ]);
  await renderHook(() => useHealthPeriodSync());

  const since = mockRead.mock.calls[0][0];
  expect([since.getFullYear(), since.getMonth() + 1, since.getDate()].map((n) => String(n).padStart(2, '0')).join('-'))
    .toBe(dayAgo(410));
  expect(mockSync.mock.calls).toEqual([[[dayAgo(365)]]]);
});

// [A7] two reads at once (a return to the front during the start-up read): only the newest one's result counts.
test("an older read that answers last is dropped: it neither sends nor changes what the screen shows", async () => {
  const appState = mockAppStateChanges();
  try {
    mockFetchStarts.mockResolvedValue(reply('health'));
    const older = pending<Awaited<ReturnType<typeof readMenstrualFlow>>>();
    mockRead.mockReturnValueOnce(older.promise).mockResolvedValueOnce([]);
    const { result } = await renderHook(() => useHealthPeriodSync());

    await appState.send('background');
    await appState.send('active');
    expect(result.current.found).toBe(false);

    await act(async () => older.resolve([{ day: dayAgo(3), flow: 'medium', cycleStart: true }]));

    expect(mockSync).not.toHaveBeenCalled();
    expect(result.current.found).toBe(false);
  } finally {
    appState.restore();
  }
});

// [A8] signed out: Health is never read, a read still answering for the last login is dropped, and the front never syncs.
test('signing out drops a read still answering and stops syncing on return to the front', async () => {
  const appState = mockAppStateChanges();
  try {
    mockFetchStarts.mockResolvedValue(reply('health'));
    const answering = pending<Awaited<ReturnType<typeof readMenstrualFlow>>>();
    mockRead.mockReturnValueOnce(answering.promise);
    let enabled = true;
    const { result, rerender } = await renderHook(() => useHealthPeriodSync(enabled));

    enabled = false;
    await rerender();
    await act(async () => answering.resolve([{ day: dayAgo(3), flow: 'medium', cycleStart: true }]));

    expect(mockSync).not.toHaveBeenCalled();
    expect(mockRead).toHaveBeenCalledTimes(1);
    expect(result.current.found).toBeNull();
    expect(appState.remove).toHaveBeenCalled(); // no longer listening for the return to the front
  } finally {
    appState.restore();
  }
});

// [A9] a failed send is silent, never says found or bumps the reload counter, and the next return to the front retries.
test('a failed send changes nothing on screen and the next return to the front sends again', async () => {
  const appState = mockAppStateChanges();
  try {
    mockFetchStarts.mockResolvedValue(reply('health'));
    mockRead.mockResolvedValue([{ day: dayAgo(3), flow: 'medium', cycleStart: true }]);
    mockSync.mockRejectedValueOnce(new Error('offline'));
    const { result } = await renderHook(() => useHealthPeriodSync());
    expect(result.current.found).toBeNull();
    expect(result.current.synced).toBe(0);

    await appState.send('background');
    await appState.send('active');

    expect(mockSync).toHaveBeenCalledTimes(2);
    expect(result.current.found).toBe(true);
    expect(result.current.synced).toBe(1);
  } finally {
    appState.restore();
  }
});

test('Connect in Settings syncs through the same hook once she is connected', async () => {
  mockFetchStarts.mockResolvedValueOnce(reply('app'));
  mockFetchStarts.mockResolvedValue(reply('health'));
  mockRead.mockResolvedValue([{ day: dayAgo(5), flow: 'medium', cycleStart: true }]);
  const { result } = await renderHook(() => useHealthPeriodSync());
  expect(mockSync).not.toHaveBeenCalled();

  await act(async () => result.current.syncNow());

  expect(mockSync.mock.calls).toEqual([[[dayAgo(5)]]]);
  expect(result.current.found).toBe(true);
});

test("an older read answering after a newer one changes nothing: its empty result never hides the newer one's starts", async () => {
  mockFetchStarts.mockResolvedValueOnce(reply('app'));
  mockFetchStarts.mockResolvedValue(reply('health'));
  const { result } = await renderHook(() => useHealthPeriodSync());
  const answers: ((samples: MenstrualFlowSample[]) => void)[] = [];
  mockRead.mockImplementation(() => new Promise((resolve) => answers.push(resolve)));

  let older!: Promise<void>;
  let newer!: Promise<void>;
  await act(async () => {
    older = result.current.syncNow();
    newer = result.current.syncNow();
  });
  await act(async () => {
    answers[1]([{ day: dayAgo(5), flow: 'medium', cycleStart: true }]);
    await newer;
  });
  await act(async () => {
    answers[0]([]);
    await older;
  });

  expect(mockSync.mock.calls).toEqual([[[dayAgo(5)]]]);
  expect(result.current.found).toBe(true);
});
