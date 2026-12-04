import { AppState, AppStateStatus } from 'react-native';
import { act } from 'react-test-renderer';
import { useFocusOrForegroundEffect } from '@/features/useFocusOrForegroundEffect';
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

let listeners: ((state: AppStateStatus) => void)[];
const remove = jest.fn();
const send = (state: AppStateStatus) => act(async () => listeners.forEach((l) => l(state)));

beforeEach(() => {
  calls.length = 0;
  listeners = [];
  remove.mockClear();
  AppState.currentState = 'active';
  jest.spyOn(AppState, 'addEventListener').mockImplementation(((
    type: string,
    handler: (state: AppStateStatus) => void,
  ) => {
    if (type === 'change') listeners.push(handler);
    return { remove };
  }) as unknown as typeof AppState.addEventListener);
});

afterEach(() => jest.restoreAllMocks());

test('focus runs the effect once', async () => {
  await renderHook(() => useFocusOrForegroundEffect(effect));
  expect(calls).toEqual(['run']);
});

test('coming back from the background cleans up, then runs the effect again', async () => {
  await renderHook(() => useFocusOrForegroundEffect(effect));
  await send('background');
  await send('active');
  expect(calls).toEqual(['run', 'cleanup', 'run']);
});

test('pulling down Control Center (inactive to active) does not run it again', async () => {
  await renderHook(() => useFocusOrForegroundEffect(effect));
  await send('inactive');
  await send('active');
  expect(calls).toEqual(['run']);
});

test('leaving the screen stops listening and cleans up', async () => {
  const { unmount } = await renderHook(() => useFocusOrForegroundEffect(effect));
  unmount();
  expect(remove).toHaveBeenCalledTimes(1);
  expect(calls).toEqual(['run', 'cleanup']);
});
