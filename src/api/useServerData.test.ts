import { act } from 'react-test-renderer';
import { ServerError } from '@/api/server';
import { useServerData } from '@/api/useServerData';
import { renderHook } from '@/test-support/hooks';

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
