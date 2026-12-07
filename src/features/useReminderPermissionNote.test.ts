import { Alert, AppState, Linking } from 'react-native';
import { act } from 'react-test-renderer';
import { savePushToken } from '@/api/server';
import { ASK_NOTE, BLOCKED_NOTE, useReminderPermissionNote } from '@/features/useReminderPermissionNote';
import { mockAppStateChanges } from '@/test-support/appState';
import { renderHook } from '@/test-support/hooks';
import { notificationsModule as notifications, permission, PUSH_TOKEN } from '@/test-support/notifications';

jest.mock('expo-notifications', () => require('@/test-support/notifications').notificationsModule);
jest.mock('@/api/server', () => ({ savePushToken: jest.fn(async () => {}), forgetPhonePushToken: jest.fn(async () => {}) }));
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return { useFocusEffect: (effect: () => void) => useEffect(effect, [effect]) };
});

let openSettings: jest.SpyInstance;
beforeEach(() => {
  jest.clearAllMocks();
  AppState.currentState = 'active';
  openSettings = jest.spyOn(Linking, 'openSettings').mockResolvedValue();
  jest.spyOn(Alert, 'alert').mockImplementation(() => {});
});

test.each([
  // (iOS's answer now, reminder on, note shown)
  ['allowed: no note', permission('granted'), true, null],
  ['not asked yet (new or reinstalled phone): the note offers to turn them on', permission('undetermined'), true, ASK_NOTE],
  ['turned off in iPhone Settings: the note sends her there', permission('denied', false), true, BLOCKED_NOTE],
  ['reminder off: no note, whatever iOS says', permission('undetermined'), false, null],
])('%s', async (_case, now, reminderOn, text) => {
  notifications.getPermissionsAsync.mockResolvedValue(now);
  const { result } = await renderHook(() => useReminderPermissionNote(reminderOn));

  expect(result.current.note?.text ?? null).toBe(text);
  expect(notifications.requestPermissionsAsync).not.toHaveBeenCalled(); // reading never prompts
});

test('tapping the note on a phone not asked yet asks iOS, registers the phone and the note goes', async () => {
  notifications.getPermissionsAsync.mockResolvedValue(permission('undetermined'));
  const { result } = await renderHook(() => useReminderPermissionNote(true));

  notifications.requestPermissionsAsync.mockResolvedValueOnce(permission('granted'));
  notifications.getPermissionsAsync.mockResolvedValueOnce(permission('undetermined')); // read before the prompt
  notifications.getPermissionsAsync.mockResolvedValue(permission('granted'));
  await act(async () => result.current.note?.onPress());

  expect(notifications.requestPermissionsAsync).toHaveBeenCalledTimes(1);
  expect(jest.mocked(savePushToken).mock.calls).toEqual([[PUSH_TOKEN]]);
  expect(openSettings).not.toHaveBeenCalled();
  expect(result.current.note).toBeNull();
});

test('tapping the note when iOS won\'t ask again opens iPhone Settings; allowed there, the phone registers on return', async () => {
  const appState = mockAppStateChanges();
  try {
    notifications.getPermissionsAsync.mockResolvedValue(permission('denied', false));
    const { result } = await renderHook(() => useReminderPermissionNote(true));

    await act(async () => result.current.note?.onPress());
    expect(openSettings).toHaveBeenCalledTimes(1);
    expect(notifications.requestPermissionsAsync).not.toHaveBeenCalled();

    notifications.getPermissionsAsync.mockResolvedValue(permission('granted'));
    await appState.send('background');
    await appState.send('active');

    expect(jest.mocked(savePushToken).mock.calls).toEqual([[PUSH_TOKEN]]);
    expect(result.current.note).toBeNull();
  } finally {
    appState.restore();
  }
});
