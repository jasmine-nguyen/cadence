import { AppState } from 'react-native';
import { act } from 'react-test-renderer';
import { fetchWeather, ServerError, WeatherReply } from '@/api/server';
import { useWeather } from '@/features/useWeather';
import { renderHook } from '@/test-support/hooks';

jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchWeather: jest.fn(),
}));
const mockFetch = fetchWeather as jest.MockedFunction<typeof fetchWeather>;

// Focus runs the effect like a mount; `refocus` runs the latest one again, as coming back to the screen does.
const mockFocus: { effect?: () => void } = {};
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return {
    useFocusEffect: (effect: () => void) => {
      mockFocus.effect = effect;
      useEffect(effect, [effect]);
    },
  };
});
const refocus = () => act(async () => mockFocus.effect?.());

const forecast = (date: string, time = '18:00'): WeatherReply => ({
  date,
  time,
  tempC: 13,
  rainChance: 0,
  condition: 'cloudy',
});

beforeEach(() => {
  jest.clearAllMocks();
  AppState.currentState = 'active';
});

test('no date asks for no forecast', async () => {
  const { result } = await renderHook(() => useWeather(null));
  expect(mockFetch).not.toHaveBeenCalled();
  expect(result.current).toBeNull();
});

test('the forecast for the date arrives', async () => {
  mockFetch.mockResolvedValueOnce(forecast('2026-11-25'));
  const { result } = await renderHook(() => useWeather('2026-11-25'));
  expect(mockFetch).toHaveBeenCalledWith('2026-11-25');
  expect(result.current).toEqual(forecast('2026-11-25'));
});

test.each([
  ['the weather service is down (503)', new ServerError(503, 'weather unavailable')],
  ['the network fails', new Error('Network request failed')],
])('the weather hides when %s', async (_case, error) => {
  mockFetch.mockRejectedValueOnce(error);
  const { result } = await renderHook(() => useWeather('2026-11-25'));
  expect(result.current).toBeNull();
});

// [A12] She skips today's run: the screen stops asking (null date) and the old chip goes.
test('the forecast clears when the run no longer wants one', async () => {
  mockFetch.mockResolvedValueOnce(forecast('2026-11-25'));
  let date: string | null = '2026-11-25';
  const { result, rerender } = await renderHook(() => useWeather(date));
  expect(result.current).toEqual(forecast('2026-11-25'));

  date = null;
  await rerender();
  expect(result.current).toBeNull();
  expect(mockFetch).toHaveBeenCalledTimes(1);
});

test('coming back to the screen fetches again, so a changed reminder time shows', async () => {
  mockFetch.mockResolvedValueOnce(forecast('2026-11-25'));
  mockFetch.mockResolvedValueOnce(forecast('2026-11-25', '07:00'));
  const { result } = await renderHook(() => useWeather('2026-11-25'));
  expect(result.current?.time).toBe('18:00');

  await refocus();
  expect(mockFetch).toHaveBeenCalledTimes(2);
  expect(result.current?.time).toBe('07:00');
});

test('a failed fetch on coming back hides the old forecast', async () => {
  mockFetch.mockResolvedValueOnce(forecast('2026-11-25'));
  mockFetch.mockRejectedValueOnce(new Error('Network request failed'));
  const { result } = await renderHook(() => useWeather('2026-11-25'));

  await refocus();
  expect(result.current).toBeNull();
});

test('a reply for a date she has moved on from is dropped', async () => {
  let resolveOld: (w: WeatherReply) => void = () => {};
  mockFetch.mockReturnValueOnce(new Promise((resolve) => (resolveOld = resolve)));
  mockFetch.mockResolvedValueOnce(forecast('2026-11-26'));
  let date = '2026-11-25';
  const { result, rerender } = await renderHook(() => useWeather(date));

  date = '2026-11-26';
  await rerender();
  await act(async () => resolveOld(forecast('2026-11-25')));
  expect(result.current).toEqual(forecast('2026-11-26'));
});

// She leaves the app on Today overnight and comes back (e.g. from the reminder): the screen never
// lost focus, so only the app's return from the background can trigger the new day's fetch.
test('coming back to the app from the background fetches the forecast again', async () => {
  const listeners: ((state: string) => void)[] = [];
  const spy = jest.spyOn(AppState, 'addEventListener').mockImplementation(((
    type: string,
    handler: (state: string) => void,
  ) => {
    if (type === 'change') listeners.push(handler);
    return { remove: jest.fn() };
  }) as unknown as typeof AppState.addEventListener);
  try {
    mockFetch.mockResolvedValueOnce(forecast('2026-11-25'));
    mockFetch.mockResolvedValueOnce(forecast('2026-11-25', '07:00'));
    const { result } = await renderHook(() => useWeather('2026-11-25'));
    expect(mockFetch).toHaveBeenCalledTimes(1);

    await act(async () => listeners.forEach((listener) => listener('background')));
    await act(async () => listeners.forEach((listener) => listener('active')));

    expect(mockFetch).toHaveBeenCalledTimes(2);
    expect(result.current?.time).toBe('07:00');
  } finally {
    spy.mockRestore();
  }
});
