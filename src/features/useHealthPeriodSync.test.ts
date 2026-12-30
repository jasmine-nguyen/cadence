import { AppState } from 'react-native';
import { act } from 'react-test-renderer';
import { fetchPeriodStarts, PeriodStartsReply, syncHealthPeriodStarts } from '@/api/server';
import { useHealthPeriodSync } from '@/features/useHealthPeriodSync';
import { readMenstrualFlow } from '@/health/periodHealth';
import { mockAppStateChanges } from '@/test-support/appState';
import { renderHook } from '@/test-support/hooks';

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
function dayAgo(daysAgo: number): string {
  const day = new Date();
  day.setDate(day.getDate() - daysAgo);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`;
}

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
