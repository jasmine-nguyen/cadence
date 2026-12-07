import { useEffect, useRef } from 'react';
import Constants from 'expo-constants';
import * as Notifications from 'expo-notifications';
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
 * Save this phone's push token on the server. `ask` shows iOS's permission prompt when she hasn't answered it yet
 * (only when she turns the reminder on); without it, a phone not already allowed is left alone.
 * 'denied' when notifications are off for Cadence.
 */
export async function registerForReminders({ ask }: { ask: boolean }): Promise<'registered' | 'denied'> {
  let { granted, canAskAgain } = await Notifications.getPermissionsAsync();
  if (!granted && ask && canAskAgain) ({ granted } = await Notifications.requestPermissionsAsync());
  if (!granted) return 'denied';
  await savePushToken(await phonePushToken());
  return 'registered';
}

async function phonePushToken(): Promise<string> {
  const projectId = Constants.expoConfig?.extra?.eas?.projectId as string | undefined;
  return (await Notifications.getExpoPushTokenAsync({ projectId })).data;
}

/** How long sign out waits for the server to forget this phone: the login is revoked after it, and a log-in waits too. */
const FORGET_WAIT_MS = 5000;

/**
 * Stop reminders to this phone (sign out): the server forgets only this phone's token, never prompting; with no
 * permission or no token there's nothing to forget. Settles after FORGET_WAIT_MS at most; a slower call carries on
 * in the background, and the next person's sign-in moves the token to their account anyway.
 */
export async function forgetPushToken(): Promise<void> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const waited = new Promise<void>((resolve) => {
    timer = setTimeout(resolve, FORGET_WAIT_MS);
  });
  try {
    await Promise.race([forgetThisPhone(), waited]);
  } finally {
    clearTimeout(timer);
  }
}

async function forgetThisPhone(): Promise<void> {
  if (!(await Notifications.getPermissionsAsync()).granted) return;
  await forgetPhonePushToken(await phonePushToken());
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
