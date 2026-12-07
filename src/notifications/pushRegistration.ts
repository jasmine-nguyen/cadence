import { useEffect, useRef } from 'react';
import { Alert } from 'react-native';
import Constants from 'expo-constants';
import * as Notifications from 'expo-notifications';
import * as SecureStore from 'expo-secure-store';
import { forgetPhonePushToken, savePushToken } from '@/api/server';

/**
 * The daily reminder on this phone: the server sends it through Expo's push service to the token saved here.
 * The reminder holds only the run and its minutes; tapping it opens Today, which shows WHY TODAY.
 */

// A reminder that arrives while the app is open still shows.
Notifications.setNotificationHandler({
  handleNotification: async () => ({
    shouldShowBanner: true,
    shouldShowList: true,
    shouldPlaySound: true,
    shouldSetBadge: false,
  }),
});

/**
 * The token this phone last saved on the server, so sign out can forget it even once notifications are off (iOS then
 * gives no token). Its own key: sign out empties the login's keys first, and this one only after the forget.
 */
const REGISTERED_PUSH_TOKEN_KEY = 'cadence.registeredPushToken';

/**
 * Save this phone's push token on the server. `ask` shows iOS's permission prompt when she hasn't answered it yet
 * (only when she turns the reminder on); without it, a phone not already allowed is left alone.
 * 'denied' when notifications are off for Cadence.
 */
export async function registerForReminders({ ask }: { ask: boolean }): Promise<'registered' | 'denied'> {
  let { granted, canAskAgain } = await Notifications.getPermissionsAsync();
  if (!granted && ask && canAskAgain) ({ granted } = await Notifications.requestPermissionsAsync());
  if (!granted) return 'denied';
  const token = await phonePushToken();
  await savePushToken(token);
  await SecureStore.setItemAsync(REGISTERED_PUSH_TOKEN_KEY, token);
  return 'registered';
}

/**
 * Register this phone for the daily reminder. `ask` (turning the switch on, or tapping Settings' note) may show iOS's
 * prompt, and says so when notifications are off; on load it only refreshes an allowed phone's token. Failures never
 * block anything.
 */
export async function registerQuietly(ask: boolean): Promise<void> {
  try {
    const result = await registerForReminders({ ask });
    if (result === 'denied' && ask) {
      Alert.alert('Notifications are off', 'Turn on notifications for Cadence in iPhone Settings.');
    }
  } catch {
    // No push token (e.g. a simulator) or offline: the reminder stays saved; the next load tries again.
  }
}

/** Whether Cadence may notify on this phone, read without prompting: 'blocked' when iOS won't ask again. */
export type PhoneNotifications = 'allowed' | 'askable' | 'blocked';

export async function phoneNotifications(): Promise<PhoneNotifications> {
  const { granted, canAskAgain } = await Notifications.getPermissionsAsync();
  return granted ? 'allowed' : canAskAgain ? 'askable' : 'blocked';
}

async function phonePushToken(): Promise<string> {
  const projectId = Constants.expoConfig?.extra?.eas?.projectId as string | undefined;
  return (await Notifications.getExpoPushTokenAsync({ projectId })).data;
}

/** How long sign out waits for the server to forget this phone: the login is revoked after it, and a log-in waits too. */
const FORGET_WAIT_MS = 5000;

/**
 * Stop reminders to this phone (sign out): the server forgets only this phone's token, never prompting. That's the
 * token it last registered; with none remembered, the phone's own token, and with no permission or no token there's
 * nothing to forget. Settles after FORGET_WAIT_MS at most; a server call already sent carries on in the background,
 * and the next person's sign-in moves the token to their account anyway.
 */
export async function forgetPushToken(): Promise<void> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let gaveUp = false;
  const waited = new Promise<void>((resolve) => {
    timer = setTimeout(() => {
      gaveUp = true;
      resolve();
    }, FORGET_WAIT_MS);
  });
  try {
    await Promise.race([forgetThisPhone(() => gaveUp), waited]);
  } finally {
    clearTimeout(timer);
  }
}

async function forgetThisPhone(gaveUp: () => boolean): Promise<void> {
  const registered = await SecureStore.getItemAsync(REGISTERED_PUSH_TOKEN_KEY);
  if (registered) {
    if (gaveUp()) return;
    try {
      await forgetPhonePushToken(registered);
    } finally {
      // Past the wait, the next person may have registered this phone since: keep what they saved.
      if (!gaveUp()) await SecureStore.deleteItemAsync(REGISTERED_PUSH_TOKEN_KEY);
    }
    return;
  }
  if (!(await Notifications.getPermissionsAsync()).granted) return;
  const token = await phonePushToken();
  // Past the wait, sign out has moved on and the next person may be logged in: the call could go as their login.
  if (gaveUp()) return;
  await forgetPhonePushToken(token);
}

/**
 * A tapped reminder opens Today (`open('/(tabs)')`), once per tap, as soon as `ready` (signed in, past the start
 * screen). Covers a tap that launched the app too. Other notifications are ignored.
 */
export function useReminderTap(ready: boolean, open: (route: '/(tabs)') => void): void {
  const response = Notifications.useLastNotificationResponse();
  // The hook keeps returning the last tap: remember it, so a re-render doesn't open Today again.
  const handled = useRef<string | null>(null);

  useEffect(() => {
    if (!ready || !response) return;
    const id = response.notification.request.identifier;
    if (handled.current === id) return;
    handled.current = id;
    Notifications.clearLastNotificationResponse(); // so the next launch doesn't replay it
    if (response.notification.request.content.data?.screen === 'today') open('/(tabs)');
  }, [ready, response, open]);
}
