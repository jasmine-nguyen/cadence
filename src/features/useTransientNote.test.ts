import { act } from 'react-test-renderer';
import { useTransientNote } from '@/features/useTransientNote';
import { mockAppStateChanges } from '@/test-support/appState';
import { renderHook } from '@/test-support/hooks';

// Focus runs the effect like a mount; unmounting is the blur (its cleanup runs).
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return {
    useFocusEffect: (effect: () => void) => useEffect(effect, [effect]),
  };
});

let appState: ReturnType<typeof mockAppStateChanges>;

beforeEach(() => {
  appState = mockAppStateChanges();
});

afterEach(() => appState.restore());

test('a note stays while the screen is up and goes once the app comes back from the background', async () => {
  const { result } = await renderHook(() => useTransientNote());
  await act(async () => result.current[1]('Your watch updates tonight at 10pm.'));
  await appState.send('inactive');
  await appState.send('active');
  expect(result.current[0]).toBe('Your watch updates tonight at 10pm.');

  await appState.send('background');
  await appState.send('active');
  expect(result.current[0]).toBeNull();
});
