import { AppState, AppStateStatus } from 'react-native';
import { act } from 'react-test-renderer';

/**
 * Fakes the app moving between foreground and background. Starts `active`; `send(state)` delivers a
 * change to every 'change' listener; `remove` is the subscriptions' remove; `restore` undoes the spy.
 */
export function mockAppStateChanges() {
  AppState.currentState = 'active';
  const listeners: ((state: AppStateStatus) => void)[] = [];
  const remove = jest.fn();
  const spy = jest.spyOn(AppState, 'addEventListener').mockImplementation(((
    type: string,
    handler: (state: AppStateStatus) => void,
  ) => {
    if (type === 'change') listeners.push(handler);
    return { remove };
  }) as unknown as typeof AppState.addEventListener);
  const send = (state: AppStateStatus) =>
    act(async () => listeners.forEach((listener) => listener(state)));
  return { send, remove, restore: () => spy.mockRestore() };
}
