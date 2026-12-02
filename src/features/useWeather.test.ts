import { act } from 'react-test-renderer';
import { fetchWeather, ServerError, WeatherReply } from '@/api/server';
import { useWeather } from '@/features/useWeather';
import { renderHook } from '@/test-support/hooks';

jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchWeather: jest.fn(),
}));
const mockFetch = fetchWeather as jest.MockedFunction<typeof fetchWeather>;

const forecast = (date: string): WeatherReply => ({
  date,
  time: '18:00',
  tempC: 13,
  rainChance: 0,
  condition: 'cloudy',
});

beforeEach(() => jest.clearAllMocks());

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
