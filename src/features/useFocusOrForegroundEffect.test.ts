import { useFocusOrForegroundEffect } from '@/features/useFocusOrForegroundEffect';
import { mockAppStateChanges } from '@/test-support/appState';
import { renderHook } from '@/test-support/hooks';

// Focus runs the effect like a mount; unmounting is the blur (its cleanup runs).
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return {
    useFocusEffect: (effect: () => void) => useEffect(effect, [effect]),
  };
});

const calls: string[] = [];
const effect = () => {
  calls.push('run');
  return () => {
    calls.push('cleanup');
  };
};

let appState: ReturnType<typeof mockAppStateChanges>;

beforeEach(() => {
  calls.length = 0;
  appState = mockAppStateChanges();
});

afterEach(() => appState.restore());

test('focus runs the effect once', async () => {
  await renderHook(() => useFocusOrForegroundEffect(effect));
  expect(calls).toEqual(['run']);
});

test('coming back from the background cleans up, then runs the effect again', async () => {
  await renderHook(() => useFocusOrForegroundEffect(effect));
  await appState.send('background');
  await appState.send('active');
  expect(calls).toEqual(['run', 'cleanup', 'run']);
});

test('pulling down Control Center (inactive to active) does not run it again', async () => {
  await renderHook(() => useFocusOrForegroundEffect(effect));
  await appState.send('inactive');
  await appState.send('active');
  expect(calls).toEqual(['run']);
});

test('leaving the screen stops listening and cleans up', async () => {
  const { unmount } = await renderHook(() => useFocusOrForegroundEffect(effect));
  unmount();
  expect(appState.remove).toHaveBeenCalledTimes(1);
  expect(calls).toEqual(['run', 'cleanup']);
});
