import { AppState, AppStateStatus } from 'react-native';
import { act } from 'react-test-renderer';

/**
 * Fakes the app moving between foreground and background. Starts `active`; `send(state)` delivers a
 * change to every 'change' listener; `remove` is the subscriptions' remove; `restore` puts the setup's listener back.
 */
export function mockAppStateChanges() {
  AppState.currentState = 'active';
  const listeners: ((state: AppStateStatus) => void)[] = [];
  const remove = jest.fn();
  // Swapped by hand: React Native's Jest setup makes this a mock already, and `mockRestore` on a spy over it
  // would leave it returning undefined, so a later unmount's `sub.remove()` would throw.
  const original = AppState.addEventListener;
  AppState.addEventListener = ((
    type: string,
    handler: (state: AppStateStatus) => void,
  ) => {
    if (type === 'change') listeners.push(handler);
    return { remove };
  }) as unknown as typeof AppState.addEventListener;
  const send = (state: AppStateStatus) =>
    act(async () => listeners.forEach((listener) => listener(state)));
  const restore = () => {
    AppState.addEventListener = original;
  };
  return { send, remove, restore };
}
