import type { Me, SettingsChange } from '@/api/server';
import type { SettingsState } from './types';

/** Settings as the server saves them (`/me`) ↔ as the Settings screen shows them. */

/** The reminder time the switch turns on (CAD-18 may make it editable). 'HH:MM', 24-hour. */
export const DEFAULT_REMINDER_TIME = '18:00';
/** Shoe replacement threshold when none is saved. */
export const DEFAULT_SHOE_THRESHOLD_KM = 500;

/** '18:00' → '6:00 PM'. */
export function displayTime(hhmm: string): string {
  const [hours, minutes] = hhmm.split(':').map(Number);
  const hour12 = hours % 12 === 0 ? 12 : hours % 12;
  return `${hour12}:${String(minutes).padStart(2, '0')} ${hours < 12 ? 'AM' : 'PM'}`;
}

/** The screen's settings from `/me`, including the last watch sync. */
export function settingsFromMe(me: Me, base: SettingsState): SettingsState {
  return {
    ...base,
    dailyReminder: me.reminderTime !== null,
    reminderTime: displayTime(me.reminderTime ?? DEFAULT_REMINDER_TIME),
    units: me.units === 'mi' ? 'mi' : 'km',
    shoeThresholdKm: me.shoeThresholdKm ?? DEFAULT_SHOE_THRESHOLD_KM,
    corosSyncedAt: me.corosSyncedAt,
  };
}

/** A screen change as `PATCH /me` takes it: the reminder switch saves a time, or null for off. */
export function settingsPatch(change: Partial<SettingsState>): SettingsChange {
  const patch: SettingsChange = {};
  if (change.dailyReminder !== undefined) {
    patch.reminderTime = change.dailyReminder ? DEFAULT_REMINDER_TIME : null;
  }
  if (change.units !== undefined) patch.units = change.units;
  if (change.shoeThresholdKm !== undefined) patch.shoeThresholdKm = change.shoeThresholdKm;
  return patch;
}
