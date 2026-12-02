import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { savePushToken } from '@/api/server';
import { registerForReminders, useReminderTap } from '@/notifications/pushRegistration';
import { notificationsModule as notifications, permission, PUSH_TOKEN, tappedNotification } from '@/test-support/notifications';

jest.mock('expo-notifications', () => require('@/test-support/notifications').notificationsModule);
jest.mock('@/api/server', () => ({ savePushToken: jest.fn(async () => {}) }));

beforeEach(() => jest.clearAllMocks());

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
