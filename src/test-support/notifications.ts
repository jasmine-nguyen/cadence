/**
 * A stand-in for `expo-notifications` (the phone's notification system): permission answers, a push token and the
 * last tapped notification. Use it with
 * `jest.mock('expo-notifications', () => require('@/test-support/notifications').notificationsModule)`.
 */

export const PUSH_TOKEN = 'ExponentPushToken[test-phone]';

export const notificationsModule = {
  setNotificationHandler: jest.fn(),
  getPermissionsAsync: jest.fn(),
  requestPermissionsAsync: jest.fn(),
  getExpoPushTokenAsync: jest.fn(async () => ({ type: 'expo', data: PUSH_TOKEN })),
  useLastNotificationResponse: jest.fn((): unknown => null),
  clearLastNotificationResponse: jest.fn(),
};

/** What iOS answers when asked whether Cadence may notify (`getPermissionsAsync` / `requestPermissionsAsync`). */
export function permission(status: 'granted' | 'denied' | 'undetermined', canAskAgain = status === 'undetermined') {
  return { status, granted: status === 'granted', canAskAgain, expires: 'never' };
}

/** A tapped notification with this id and data, as `useLastNotificationResponse` returns it. */
export function tappedNotification(identifier: string, data: Record<string, unknown>) {
  return {
    actionIdentifier: 'expo.modules.notifications.actions.DEFAULT',
    notification: { date: 0, request: { identifier, content: { title: null, body: null, data }, trigger: null } },
  };
}
