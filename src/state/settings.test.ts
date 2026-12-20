import type { Me } from "@/api/server";
import { displayTime, settingsFromMe, settingsPatch } from "@/state/settings";
import type { SettingsState } from "@/state/types";
import { meReply } from "@/test-support/server";

// What the screen holds before /me arrives.
const base: SettingsState = {
  dailyReminder: true,
  reminderTime: "9:00 AM",
  units: "mi",
  shoeThresholdKm: 700,
  lthrBpm: 160,
  maxHrBpm: 180,
  corosSyncedAt: "2026-11-01T11:04:00+00:00",
  watchSyncPending: false,
};

describe("settings saved on the server show on the Settings screen and save back", () => {
  it.each<[string, Partial<Me>, SettingsState]>([
    [
      "nothing saved yet: reminder off, 500 km, kilometres, no heart rate, never synced",
      {
        units: null,
        dailyReminder: false,
        reminderTime: null,
        shoeThresholdKm: null,
        lthrBpm: null,
        maxHrBpm: null,
        corosSyncedAt: null,
        watchSyncPending: false,
      },
      {
        dailyReminder: false,
        reminderTime: "6:00 PM",
        units: "km",
        shoeThresholdKm: 500,
        lthrBpm: null,
        maxHrBpm: null,
        corosSyncedAt: null,
        watchSyncPending: false,
      },
    ],
    [
      "her saved values and last watch sync",
      {
        units: "mi",
        dailyReminder: true,
        reminderTime: "18:00",
        shoeThresholdKm: 650,
        lthrBpm: 153,
        maxHrBpm: 169,
        corosSyncedAt: "2026-11-29T11:04:00+00:00",
        watchSyncPending: false,
      },
      {
        dailyReminder: true,
        reminderTime: "6:00 PM",
        units: "mi",
        shoeThresholdKm: 650,
        lthrBpm: 153,
        maxHrBpm: 169,
        corosSyncedAt: "2026-11-29T11:04:00+00:00",
        watchSyncPending: false,
      },
    ],
    [
      "reminder off with a picked time: the time is kept for switching back on",
      { dailyReminder: false, reminderTime: "07:15" },
      {
        ...base,
        dailyReminder: false,
        reminderTime: "7:15 AM",
        units: "km",
        shoeThresholdKm: 500,
        lthrBpm: null,
        maxHrBpm: null,
        corosSyncedAt: null,
        watchSyncPending: false,
      },
    ],
  ])("%s", (_case, saved, shown) => {
    expect(settingsFromMe(meReply(saved), base)).toEqual(shown);
  });

  it("turns screen changes into the server change, and a saved change reads back the same", () => {
    expect(settingsPatch({ dailyReminder: true }, "6:00 PM")).toEqual({
      reminderTime: "18:00",
    });
    expect(settingsPatch({ dailyReminder: false }, "6:00 PM")).toEqual({
      reminderTime: null,
    });
    expect(
      settingsPatch({ units: "mi", shoeThresholdKm: 650 }, "6:00 PM"),
    ).toEqual({
      units: "mi",
      shoeThresholdKm: 650,
    });
    // Heart rate goes as a pair; both null clears it.
    expect(settingsPatch({ lthrBpm: null, maxHrBpm: null }, "6:00 PM")).toEqual({
      lthrBpm: null,
      maxHrBpm: null,
    });

    const change = {
      dailyReminder: true,
      units: "mi",
      shoeThresholdKm: 650,
      lthrBpm: 153,
      maxHrBpm: 169,
    } as const;
    const shown = settingsFromMe(
      meReply({ ...settingsPatch(change, "6:00 PM"), dailyReminder: true }),
      base,
    );
    expect(shown).toEqual({
      ...change,
      reminderTime: "6:00 PM",
      corosSyncedAt: null,
      watchSyncPending: false,
    });
  });

  // A time picked in the Settings sheet (shown 12-hour) saves as the server's 'HH:MM'.
  it.each([
    ["5:00 AM", "05:00"],
    ["7:15 AM", "07:15"],
    ["12:00 AM", "00:00"],
    ["12:45 PM", "12:45"],
    ["6:00 PM", "18:00"],
    ["9:45 PM", "21:45"],
  ])("a reminder time picked as %s saves as %s", (picked, saved) => {
    expect(settingsPatch({ reminderTime: picked }, "6:00 PM")).toEqual({
      reminderTime: saved,
    });
  });

  // [A9] Any 'HH:MM' the server accepts reads as a 12-hour time.
  it.each([
    ["00:00", "12:00 AM"],
    ["00:30", "12:30 AM"],
    ["09:05", "9:05 AM"],
    ["11:59", "11:59 AM"],
    ["12:00", "12:00 PM"],
    ["23:59", "11:59 PM"],
  ])("a saved reminder at %s shows as %s", (saved, shown) => {
    expect(displayTime(saved)).toBe(shown);
  });
});
