import { act } from 'react-test-renderer';
import { useTransientNote } from '@/features/useTransientNote';
import { mockAppStateChanges } from '@/test-support/appState';
import { renderHook } from '@/test-support/hooks';

// The screen is focused while `mockFocused` is true: a re-render after flipping it is the focus or blur.
let mockFocused = true;
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return {
    useFocusEffect: (effect: () => void) => useEffect(() => (mockFocused ? effect() : undefined), [effect, mockFocused]),
  };
});

let appState: ReturnType<typeof mockAppStateChanges>;

beforeEach(() => {
  mockFocused = true;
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

test("a move's note set while the screen is focused stays through the reloads it starts", async () => {
  const { result, rerender } = await renderHook(() => useTransientNote());
  await act(async () => result.current[1]('Your watch updates tonight at 10pm.'));
  await rerender();
  expect(result.current[0]).toBe('Your watch updates tonight at 10pm.');
});

test('a note whose reply landed after she left the screen is gone when she comes back', async () => {
  const { result, rerender } = await renderHook(() => useTransientNote());
  mockFocused = false;
  await rerender();
  await act(async () => result.current[1]('Your watch updates tonight at 10pm.'));

  mockFocused = true;
  await rerender();
  expect(result.current[0]).toBeNull();
});
