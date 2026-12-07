import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { forgetPhonePushToken, savePushToken } from '@/api/server';
import { forgetPushToken, registerForReminders, useReminderTap } from '@/notifications/pushRegistration';
import { notificationsModule as notifications, permission, PUSH_TOKEN, tappedNotification } from '@/test-support/notifications';
import { clearSecureStore } from '@/test-support/secureStore';

jest.mock('expo-notifications', () => require('@/test-support/notifications').notificationsModule);
jest.mock('@/api/server', () => ({ savePushToken: jest.fn(async () => {}), forgetPhonePushToken: jest.fn(async () => {}) }));
jest.mock('expo-secure-store', () => require('@/test-support/secureStore').secureStoreModule);

beforeEach(() => {
  jest.clearAllMocks();
  notifications.getPermissionsAsync.mockReset(); // drops an answer a test set for good
  clearSecureStore(); // nothing registered on this phone yet
});

/** She registered this phone, then turned Cadence's notifications off in iPhone Settings. */
async function registeredThenTurnedOff() {
  notifications.getPermissionsAsync.mockResolvedValueOnce(permission('granted'));
  await expect(registerForReminders({ ask: false })).resolves.toBe('registered');
  jest.clearAllMocks();
  notifications.getPermissionsAsync.mockResolvedValue(permission('denied'));
}

test.each([
  // (when, ask, iOS's answer now, its answer to the prompt, result, prompt shown)
  ['already allowed, on load', false, permission('granted'), undefined, 'registered', false],
  ['not asked yet, switch turned on, she allows', true, permission('undetermined'), permission('granted'), 'registered', true],
  ['not asked yet, switch turned on, she refuses', true, permission('undetermined'), permission('denied'), 'denied', true],
  ['not asked yet, on load: never prompts', false, permission('undetermined'), undefined, 'denied', false],
  ['turned off in iPhone Settings, switch turned on', true, permission('denied', false), undefined, 'denied', false],
])('%s', async (_when, ask, now, answer, result, prompted) => {
  notifications.getPermissionsAsync.mockResolvedValueOnce(now);
  if (answer) notifications.requestPermissionsAsync.mockResolvedValueOnce(answer);

  await expect(registerForReminders({ ask })).resolves.toBe(result);

  expect(notifications.requestPermissionsAsync).toHaveBeenCalledTimes(prompted ? 1 : 0);
  expect(jest.mocked(savePushToken).mock.calls).toEqual(result === 'registered' ? [[PUSH_TOKEN]] : []);
});

test('forgetting the token gives up waiting after 5 s, so a stalled server never holds up sign out', async () => {
  jest.useFakeTimers();
  try {
    notifications.getPermissionsAsync.mockResolvedValueOnce(permission('granted'));
    jest.mocked(forgetPhonePushToken).mockReturnValueOnce(new Promise(() => {}));
    let settled = false;
    const forgetting = forgetPushToken().then(() => {
      settled = true;
    });
    await jest.advanceTimersByTimeAsync(4999);
    expect(settled).toBe(false);
    await jest.advanceTimersByTimeAsync(1);
    await forgetting;
    expect(jest.mocked(forgetPhonePushToken).mock.calls).toEqual([[PUSH_TOKEN]]);
  } finally {
    jest.useRealTimers();
  }
});

test('a token lookup that outlasts the 5 s wait never sends the forget, so it can\'t go as the next login', async () => {
  jest.useFakeTimers();
  try {
    notifications.getPermissionsAsync.mockResolvedValueOnce(permission('granted'));
    notifications.getExpoPushTokenAsync.mockReturnValueOnce(
      new Promise((resolve) => setTimeout(() => resolve({ type: 'expo', data: PUSH_TOKEN }), 6000)),
    );
    const forgetting = forgetPushToken();
    await jest.advanceTimersByTimeAsync(5000);
    await forgetting;
    await jest.advanceTimersByTimeAsync(1000);

    expect(forgetPhonePushToken).not.toHaveBeenCalled();
  } finally {
    jest.useRealTimers();
  }
});

test.each([
  ['the server forgets it', () => {}],
  ['the call fails', () => jest.mocked(forgetPhonePushToken).mockRejectedValueOnce(new Error('offline'))],
])(
  'sign out after notifications were turned off forgets the token this phone registered, never asking iOS, and clears it when %s',
  async (_when, reply) => {
    await registeredThenTurnedOff();
    reply();

    await forgetPushToken().catch(() => {}); // sign out's clear swallows a failure

    expect(jest.mocked(forgetPhonePushToken).mock.calls).toEqual([[PUSH_TOKEN]]);
    expect(notifications.getPermissionsAsync).not.toHaveBeenCalled();
    expect(notifications.getExpoPushTokenAsync).not.toHaveBeenCalled();
    // Cleared: the next sign out has nothing remembered and, with notifications off, nothing to forget.
    await forgetPushToken();
    expect(forgetPhonePushToken).toHaveBeenCalledTimes(1);
    expect(notifications.getPermissionsAsync).toHaveBeenCalledTimes(1);
  },
);

test('a remembered-token forget that outlasts the 5 s wait keeps the token, as the next person may have registered since', async () => {
  jest.useFakeTimers();
  try {
    await registeredThenTurnedOff();
    let answer!: () => void;
    jest.mocked(forgetPhonePushToken).mockReturnValueOnce(new Promise<void>((resolve) => (answer = resolve)));
    const forgetting = forgetPushToken();
    await jest.advanceTimersByTimeAsync(5000);
    await forgetting;
    answer();
    await jest.advanceTimersByTimeAsync(0);

    await forgetPushToken();
    expect(jest.mocked(forgetPhonePushToken).mock.calls).toEqual([[PUSH_TOKEN], [PUSH_TOKEN]]);
  } finally {
    jest.useRealTimers();
  }
});

test.each([
  // (nothing remembered: when, iOS's answer, this phone's token)
  ['notifications allowed: forgets this phone only', permission('granted'), true, [[PUSH_TOKEN]]],
  ['notifications off: nothing to forget, never prompts', permission('denied'), true, []],
  ['no push token (e.g. a simulator): nothing to forget', permission('granted'), false, []],
])('sign out %s', async (_when, now, hasToken, forgotten) => {
  notifications.getPermissionsAsync.mockResolvedValueOnce(now);
  if (!hasToken) notifications.getExpoPushTokenAsync.mockRejectedValueOnce(new Error('no APNs token'));

  await forgetPushToken().catch(() => {}); // sign out's clear swallows a failure

  expect(notifications.requestPermissionsAsync).not.toHaveBeenCalled();
  expect(jest.mocked(forgetPhonePushToken).mock.calls).toEqual(forgotten);
  expect(savePushToken).not.toHaveBeenCalled();
});

test('a tapped reminder opens Today once, only when ready, and other notifications open nothing', async () => {
  const open = jest.fn();
  function Probe({ ready }: { ready: boolean }) {
    useReminderTap(ready, open);
    return null;
  }
  let renderer!: TestRenderer.ReactTestRenderer;
  const render = (ready: boolean) =>
    act(async () => {
      if (renderer) renderer.update(React.createElement(Probe, { ready }));
      else renderer = TestRenderer.create(React.createElement(Probe, { ready }));
    });

  notifications.useLastNotificationResponse.mockReturnValue(tappedNotification('tap-1', { screen: 'today' }));
  await render(false); // still on the start screen
  expect(open).not.toHaveBeenCalled();

  await render(true);
  await render(true); // the hook still returns the same tap
  expect(open.mock.calls).toEqual([['/(tabs)']]);

  notifications.useLastNotificationResponse.mockReturnValue(tappedNotification('tap-2', { other: 'x' }));
  await render(true);
  expect(open).toHaveBeenCalledTimes(1);
});
