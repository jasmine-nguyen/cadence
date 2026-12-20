import type { Me, SettingsChange } from '@/api/server';
import type { SettingsState } from './types';

/** Settings as the server saves them (`/me`) ↔ as the Settings screen shows them. */

/** The reminder time before one is picked. 'HH:MM', 24-hour. */
export const DEFAULT_REMINDER_TIME = '18:00';
/** Shoe replacement threshold when none is saved. */
export const DEFAULT_SHOE_THRESHOLD_KM = 500;
/** The settings `PATCH /me` saves. */
export const SAVED_SETTINGS = [
  'units', 'dailyReminder', 'reminderTime', 'shoeThresholdKm', 'lthrBpm', 'maxHrBpm',
] as const;
export type SavedSetting = (typeof SAVED_SETTINGS)[number];

/** '18:00' → '6:00 PM'. */
export function displayTime(hhmm: string): string {
  const [hours, minutes] = hhmm.split(':').map(Number);
  const hour12 = hours % 12 === 0 ? 12 : hours % 12;
  return `${hour12}:${String(minutes).padStart(2, '0')} ${hours < 12 ? 'AM' : 'PM'}`;
}

/** '6:00 PM' → '18:00' (the reverse of `displayTime`). */
export function savedTime(shown: string): string {
  const [, hour12, minutes, half] = /^(\d{1,2}):(\d{2}) (AM|PM)$/.exec(shown) ?? [];
  const hours = (Number(hour12) % 12) + (half === 'PM' ? 12 : 0);
  return `${String(hours).padStart(2, '0')}:${minutes}`;
}

/** The screen's settings from `/me`, including the last watch sync. */
export function settingsFromMe(me: Me, base: SettingsState): SettingsState {
  return {
    ...base,
    dailyReminder: me.dailyReminder,
    reminderTime: displayTime(me.reminderTime ?? DEFAULT_REMINDER_TIME),
    units: me.units === 'mi' ? 'mi' : 'km',
    shoeThresholdKm: me.shoeThresholdKm ?? DEFAULT_SHOE_THRESHOLD_KM,
    lthrBpm: me.lthrBpm,
    maxHrBpm: me.maxHrBpm,
    corosSyncedAt: me.corosSyncedAt,
    watchSyncPending: me.watchSyncPending,
  };
}

/**
 * A screen change as `PATCH /me` takes it. The reminder switch saves the shown time
 * (`shownTime`, e.g. '7:15 AM'), or null for off; a picked time saves as itself.
 */
export function settingsPatch(change: Partial<SettingsState>, shownTime: string): SettingsChange {
  const patch: SettingsChange = {};
  if (change.dailyReminder !== undefined) {
    patch.reminderTime = change.dailyReminder ? savedTime(change.reminderTime ?? shownTime) : null;
  } else if (change.reminderTime !== undefined) {
    patch.reminderTime = savedTime(change.reminderTime);
  }
  if (change.units !== undefined) patch.units = change.units;
  if (change.shoeThresholdKm !== undefined) patch.shoeThresholdKm = change.shoeThresholdKm;
  if (change.lthrBpm !== undefined) patch.lthrBpm = change.lthrBpm;
  if (change.maxHrBpm !== undefined) patch.maxHrBpm = change.maxHrBpm;
  return patch;
}
