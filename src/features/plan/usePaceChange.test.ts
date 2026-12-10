import { act } from 'react-test-renderer';
import { Alert } from 'react-native';
import { changePlanPace, fetchPaceChange, ServerError } from '@/api/server';
import { usePaceChange } from '@/features/plan/usePaceChange';
import { SHARED_REFUSALS } from '@/features/refusalMessages';
import { mockAppStateChanges } from '@/test-support/appState';
import { renderHook } from '@/test-support/hooks';

jest.mock('expo-router', () => require('@/test-support/nativeMocks').focusedRouterMock);
jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  changePlanPace: jest.fn(),
  fetchPaceChange: jest.fn(),
}));
const mockLoadToday = jest.fn(async () => {});
const mockSignOut = jest.fn(async () => {});
jest.mock('@/state/store', () => ({
  useStore: () => ({ loadToday: mockLoadToday, signOut: mockSignOut }),
}));

const mockChange = changePlanPace as jest.MockedFunction<typeof changePlanPace>;
const mockFetch = fetchPaceChange as jest.MockedFunction<typeof fetchPaceChange>;

// What `GET /plan/pace` replies with right now.
let latest: Awaited<ReturnType<typeof fetchPaceChange>>;

async function after(ms: number) {
  await act(async () => {
    jest.advanceTimersByTime(ms);
  });
  await act(async () => {});
}

let alert: jest.SpyInstance;
let appState: ReturnType<typeof mockAppStateChanges>;
beforeEach(() => {
  jest.clearAllMocks();
  jest.useFakeTimers();
  appState = mockAppStateChanges();
  alert = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
  latest = { status: 'none' };
  mockFetch.mockImplementation(async () => latest);
});
afterEach(() => {
  alert.mockRestore();
  appState.restore();
  jest.useRealTimers();
});

// She picks a new pace: Plan says the coach is adjusting until it finishes, then reloads with a note on what changed.
test('a pace change shows adjusting while the coach works, then reloads Plan with the new pace note', async () => {
  const onChanged = jest.fn();
  const { result, unmount } = await renderHook(() => usePaceChange(onChanged));
  expect(result.current.adjusting).toBe(false);

  mockChange.mockImplementationOnce(async () => {
    latest = {
      id: 'p1',
      status: 'running',
      progression: 'habit',
      maxRunMin: 45,
    };
    return { id: 'p1', status: 'running' };
  });
  await act(async () => {
    await result.current.change('habit', 45);
  });
  expect(mockChange).toHaveBeenCalledWith('habit', 45);
  expect(result.current.adjusting).toBe(true);

  await after(2000);
  expect(result.current.adjusting).toBe(true);
  const reloadsWhileRunning = onChanged.mock.calls.length;

  latest = {
    id: 'p1',
    status: 'done',
    progression: 'habit',
    maxRunMin: 45,
    fromDate: '2026-12-14',
    before: { weekRunMin: 90 },
    after: { weekRunMin: 80 },
    goalShiftDays: 0,
  };
  await after(2000);

  expect(result.current.adjusting).toBe(false);
  expect(onChanged.mock.calls.length).toBeGreaterThan(reloadsWhileRunning);
  expect(result.current.note).toContain('Go gently · runs up to 45 min');
  expect(alert).not.toHaveBeenCalled();
  unmount();
});

// Plan opened while a change started earlier is still running: it shows adjusting and follows it to the end.
test('a pace change already running when Plan opens shows adjusting until it finishes', async () => {
  latest = {
    id: 'p1',
    status: 'running',
    progression: 'balanced',
    maxRunMin: null,
  };
  const onChanged = jest.fn();
  const { result, unmount } = await renderHook(() => usePaceChange(onChanged));
  await act(async () => {});
  expect(result.current.adjusting).toBe(true);

  latest = {
    id: 'p1',
    status: 'failed',
    progression: 'balanced',
    maxRunMin: null,
  };
  await after(2000);

  expect(result.current.adjusting).toBe(false);
  expect(onChanged).toHaveBeenCalled();
  expect(result.current.note).toMatch(/nothing was changed/i);
  unmount();
});

// A refused change (409) says why in the shared words and never shows adjusting.
test('a refused pace change alerts the reason and does not show adjusting', async () => {
  mockChange.mockRejectedValueOnce(new ServerError(409, 'pace_change_running'));
  const { result, unmount } = await renderHook(() => usePaceChange(jest.fn()));

  await act(async () => {
    await result.current.change('goal_date', 60);
  });

  expect(alert).toHaveBeenCalledWith(SHARED_REFUSALS.paceChangeRunning.message);
  expect(result.current.adjusting).toBe(false);
  unmount();
});
