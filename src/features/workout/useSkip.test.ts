import { act } from 'react-test-renderer';
import { useSkip } from '@/features/workout/useSkip';
import { renderHook } from '@/test-support/hooks';

jest.mock('@/state/store', () => ({ useStore: () => ({ signOut: jest.fn(async () => {}) }) }));

// A skip whose reply is lost may have saved: closing the sheet then reloads, so the day shows what the server holds.
test.each([
  ['after a failed try', true, 1],
  ['without trying', false, 0],
])('closing the skip sheet %s reloads %i time(s)', async (_case, tried, reloads) => {
  const save = jest.fn().mockRejectedValue(new TypeError('Network request failed'));
  const reload = jest.fn();
  const { result } = await renderHook(() => useSkip(save, jest.fn(), 'refused', reload));

  act(() => result.current.show());
  if (tried) await act(() => result.current.confirm('too-busy'));
  act(() => result.current.close());

  expect(reload).toHaveBeenCalledTimes(reloads);
});
