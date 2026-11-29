import type { Me } from '@/api/server';
import { displayTime, settingsFromMe, settingsPatch } from '@/state/settings';
import type { SettingsState } from '@/state/types';

// What the screen holds before /me arrives; corosConnected isn't the server's to set.
const base: SettingsState = {
  dailyReminder: true,
  reminderTime: '9:00 AM',
  units: 'mi',
  shoeThresholdKm: 700,
  corosConnected: true,
};

function me(settings: Partial<Me>): Me {
  return {
    id: 'sub-1',
    email: 'jas@example.test',
    timezone: 'Australia/Melbourne',
    units: 'km',
    reminderTime: null,
    shoeThresholdKm: null,
    age: null,
    weightKg: null,
    heightCm: null,
    sex: null,
    ...settings,
  };
}

describe('settings saved on the server show on the Settings screen and save back', () => {
  it.each<[string, Partial<Me>, Omit<SettingsState, 'corosConnected'>]>([
    [
      'nothing saved yet: reminder off, 500 km, kilometres',
      { units: null, reminderTime: null, shoeThresholdKm: null },
      { dailyReminder: false, reminderTime: '6:00 PM', units: 'km', shoeThresholdKm: 500 },
    ],
    [
      'her saved values',
      { units: 'mi', reminderTime: '18:00', shoeThresholdKm: 650 },
      { dailyReminder: true, reminderTime: '6:00 PM', units: 'mi', shoeThresholdKm: 650 },
    ],
  ])('%s', (_case, saved, shown) => {
    expect(settingsFromMe(me(saved), base)).toEqual({ ...shown, corosConnected: true });
  });

  it('turns screen changes into the server change, and a saved change reads back the same', () => {
    expect(settingsPatch({ dailyReminder: true })).toEqual({ reminderTime: '18:00' });
    expect(settingsPatch({ dailyReminder: false })).toEqual({ reminderTime: null });
    expect(settingsPatch({ units: 'mi', shoeThresholdKm: 650 })).toEqual({ units: 'mi', shoeThresholdKm: 650 });

    const change = { dailyReminder: true, units: 'mi', shoeThresholdKm: 650 } as const;
    const shown = settingsFromMe(me(settingsPatch(change)), { ...base, corosConnected: false });
    expect(shown).toEqual({ ...change, reminderTime: '6:00 PM', corosConnected: false });
  });

  // [A9] Any 'HH:MM' the server accepts reads as a 12-hour time.
  it.each([
    ['00:00', '12:00 AM'],
    ['00:30', '12:30 AM'],
    ['09:05', '9:05 AM'],
    ['11:59', '11:59 AM'],
    ['12:00', '12:00 PM'],
    ['23:59', '11:59 PM'],
  ])('a saved reminder at %s shows as %s', (saved, shown) => {
    expect(displayTime(saved)).toBe(shown);
  });
});
