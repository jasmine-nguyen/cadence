import { useCallback, useRef, useState } from 'react';
import { Linking } from 'react-native';
import { useFocusOrForegroundEffect } from '@/features/useFocusOrForegroundEffect';
import { phoneNotifications, PhoneNotifications, registerQuietly } from '@/notifications/pushRegistration';

/** Settings' note under the reminder row: the reminder is on, but this phone can't show it. */
export interface ReminderPermissionNote {
  text: string;
  onPress: () => Promise<void>;
}

export const ASK_NOTE = 'Notifications are off on this phone. Tap to turn them on.';
export const BLOCKED_NOTE = 'Notifications are off for Cadence in iPhone Settings. Tap to open Settings.';

/**
 * Log-in and start-up never prompt, so a new or reinstalled phone stays unregistered with the reminder on: this
 * reads iOS's permission (never prompting) on focus and on return to the front, and its note's tap asks iOS, or
 * opens iPhone Settings once iOS won't ask again. Allowed since the last look (e.g. in iPhone Settings), the phone
 * registers. `recheck` reads it again after the app asked iOS itself (turning the switch on).
 */
export function useReminderPermissionNote(reminderOn: boolean): {
  note: ReminderPermissionNote | null;
  recheck: () => Promise<void>;
} {
  const [permission, setPermission] = useState<PhoneNotifications | null>(null);
  const last = useRef<PhoneNotifications | null>(null);

  const check = useCallback(async (registerIfAllowed: boolean) => {
    let now: PhoneNotifications;
    try {
      now = await phoneNotifications();
    } catch {
      return; // no answer: keep what's shown
    }
    if (registerIfAllowed && now === 'allowed' && last.current !== null && last.current !== 'allowed') {
      void registerQuietly(false);
    }
    last.current = now;
    setPermission(now);
  }, []);
  const recheck = useCallback(() => check(false), [check]);

  useFocusOrForegroundEffect(
    useCallback(() => {
      void check(true);
    }, [check]),
  );

  let note: ReminderPermissionNote | null = null;
  if (reminderOn && permission === 'askable') {
    note = {
      text: ASK_NOTE,
      onPress: async () => {
        await registerQuietly(true);
        await recheck();
      },
    };
  } else if (reminderOn && permission === 'blocked') {
    // Back from iPhone Settings, the return to the front checks again and registers an allowed phone.
    note = { text: BLOCKED_NOTE, onPress: () => Linking.openSettings() };
  }
  return { note, recheck };
}
