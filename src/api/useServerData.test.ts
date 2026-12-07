import { act } from 'react-test-renderer';
import { ServerError } from '@/api/server';
import { useServerData } from '@/api/useServerData';
import { renderHook } from '@/test-support/hooks';
import { pending } from '@/test-support/pending';

const mockSignOut = jest.fn(async () => {});
jest.mock('@/state/store', () => ({ useStore: () => ({ signOut: mockSignOut }) }));
jest.mock('@/features/useFocusOrForegroundEffect', () => ({
  useFocusOrForegroundEffect: (effect: () => void) => require('react').useEffect(effect, [effect]),
}));

test('a refused login on a screen load signs her out', async () => {
  await renderHook(() => useServerData(() => Promise.reject(new ServerError(403))));
  await act(async () => {});
  expect(mockSignOut).toHaveBeenCalledTimes(1);
});

// A slow load started before a change (e.g. a focus reload, then a move's reload) must not put the old data back.
test.each([
  ['a reply', (old: ReturnType<typeof pending<string>>) => old.resolve('old')],
  ['a failure', (old: ReturnType<typeof pending<string>>) => old.reject(new ServerError(503))],
])('an older load whose %s lands after the newer one is ignored', async (_kind, settleOld) => {
  const replies = [pending<string>(), pending<string>()];
  let calls = 0;
  const { result } = await renderHook(() => useServerData(() => replies[calls++].promise));
  act(() => result.current.reload());

  await act(async () => replies[1].resolve('new'));
  await act(async () => settleOld(replies[0]));

  expect(result.current.data).toBe('new');
  expect(result.current.error).toBeNull();
});
