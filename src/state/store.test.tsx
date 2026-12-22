import React from "react";
import TestRenderer, { act } from "react-test-renderer";
import { Alert } from "react-native";
import { AuthError, OFFLINE_MESSAGE } from "@/auth/cognito";
import { clearSession, restoreSession, saveSession } from "@/auth/session";
import {
  fetchMe,
  forgetPhonePushToken,
  Me,
  savePushToken,
  ServerError,
  SettingsChange,
  updateMe,
} from "@/api/server";
import {
  notificationsModule as notifications,
  permission,
  PUSH_TOKEN,
} from "@/test-support/notifications";
import { clearSecureStore } from "@/test-support/secureStore";
import { seedSettings } from "@/state/data";
import { settingsFromMe } from "@/state/settings";
import type { SettingsState } from "@/state/types";
import { StoreProvider, useStore } from "@/state/store";
import { replyWith, restoreFetch } from "@/test-support/cognito";
import { meReply } from "@/test-support/server";
import { pending } from "@/test-support/pending";
import { planGenerationRequest } from "@/features/onboarding/planGeneration";
import { isoDate } from "@/state/dates";
// The start screen (Expo Router owns app/, so its test lives here with the store it starts).
import Index from "../../app/index";

jest.mock("@/config", () => require("@/test-support/cognito").testConfigModule);
jest.mock("@/auth/session", () => ({
  // As the real one: its last calls (stopping reminders) run inside the clear, and can't fail it.
  clearSession: jest.fn(async (lastCalls?: () => Promise<void>) => {
    await lastCalls?.().catch(() => {});
  }),
  saveSession: jest.fn(async () => {}),
  getIdToken: jest.fn(async () => "id-token"),
  restoreSession: jest.fn(async () => null),
}));
jest.mock("@/api/server", () => ({
  ...jest.requireActual("@/api/server"),
  fetchMe: jest.fn(),
  updateMe: jest.fn(),
  savePushToken: jest.fn(async () => {}),
  forgetPhonePushToken: jest.fn(async () => {}),
}));
jest.mock(
  "expo-secure-store",
  () => require("@/test-support/secureStore").secureStoreModule,
);
jest.mock("expo-router", () => ({ Redirect: () => null }));
jest.mock("@/components", () => ({ Screen: () => null }));
jest.mock(
  "expo-notifications",
  () => require("@/test-support/notifications").notificationsModule,
);

const mockFetchMe = fetchMe as jest.MockedFunction<typeof fetchMe>;
const mockUpdateMe = updateMe as jest.MockedFunction<typeof updateMe>;
const mockSavePushToken = savePushToken as jest.MockedFunction<
  typeof savePushToken
>;
const mockForgetPhonePushToken = jest.mocked(forgetPhonePushToken);

let store: ReturnType<typeof useStore>;
function Probe() {
  store = useStore();
  return null;
}

async function renderStore() {
  await act(async () => {
    TestRenderer.create(
      <StoreProvider>
        <Probe />
      </StoreProvider>,
    );
  });
}

/** Signed in with `saved` loaded from /me, as after an app restart. */
async function signedInWith(saved: Partial<Me>) {
  await renderStore();
  mockFetchMe.mockResolvedValueOnce(meReply(saved));
  await act(async () =>
    store.setAuth({ status: "signedIn", email: "jas@example.test" }),
  );
  await act(async () => store.checkAccount());
}

/** Signed out, with Cognito set to accept the next log-in; the test sets /me's reply. */
async function readyToLogIn() {
  await renderStore();
  replyWith(200, {
    AuthenticationResult: { IdToken: "id", RefreshToken: "r", ExpiresIn: 3600 },
  });
}

let alert: jest.SpyInstance;
beforeEach(() => {
  jest.clearAllMocks();
  clearSecureStore(); // no token remembered from another test's registration
  // Unless a test sets a reply, /me is out of reach (e.g. the re-read after a failed save).
  mockFetchMe.mockReset().mockRejectedValue(offline());
  alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
});
afterEach(restoreFetch);

const offline = () => new AuthError("offline", OFFLINE_MESSAGE);

test("[A5] a restart loads her saved settings from /me, and sign out puts the empty-profile values back", async () => {
  await signedInWith({
    units: "mi",
    dailyReminder: true,
    reminderTime: "18:00",
    shoeThresholdKm: 650,
  });
  expect(store.settings).toEqual({
    ...seedSettings,
    units: "mi",
    dailyReminder: true,
    shoeThresholdKm: 650,
  });

  await act(async () => store.signOut());
  expect(store.settings).toEqual(seedSettings);
  expect(clearSession).toHaveBeenCalledTimes(1);
});

// A new plan starts from the answers she saved last time; "none" comes back as the None chip, 5+ runs as "3+".
const savedAnswers: Partial<Me> = {
  age: 41,
  weightKg: 64.5,
  heightCm: 165,
  sex: "na",
  runningBackground: "occasional",
  runsPerWeekNow: 5,
  injuries: [],
};
test.each([
  ["a restart", () => signedInWith(savedAnswers)],
  [
    "a fresh sign-in",
    async () => {
      await readyToLogIn();
      mockFetchMe.mockResolvedValueOnce(meReply(savedAnswers));
      await act(async () => store.logIn("jas@example.test", "secret-pass"));
    },
  ],
])(
  "%s prefills onboarding from her saved profile and background",
  async (_when, signIn) => {
    await signIn();

    expect(store.onboarding.profile).toEqual({
      age: 41,
      weight: 64.5,
      height: 165,
      sex: "na",
    });
    expect(store.onboarding.background).toEqual({
      ability: "occasional",
      frequency: 3,
      injuries: ["none"],
    });
  },
);

// [A4] Answers she has already typed win over the saved ones; fields never saved keep the onboarding defaults.
test("a restart prefill keeps her typed answers and the defaults for anything never saved", async () => {
  await renderStore();
  const defaults = store.onboarding.background;
  act(() =>
    store.setOnboarding((o) => ({ ...o, profile: { age: 29, sex: "male" } })),
  );
  mockFetchMe.mockResolvedValueOnce(
    meReply({ age: 41, weightKg: 64.5, sex: "female" }),
  );
  await act(async () =>
    store.setAuth({ status: "signedIn", email: "jas@example.test" }),
  );
  await act(async () => store.checkAccount());

  expect(store.onboarding.profile).toEqual({
    age: 29,
    weight: 64.5,
    height: undefined,
    sex: "male",
  });
  expect(store.onboarding.background).toEqual(defaults);
});

// [A5] A first build sends no made-up profile values and no target date (the seeded 34/72/178 and '9 Aug 2026' are gone),
// and starts on Balanced with no run cap.
test("a fresh onboarding sends no profile numbers, no target date, 0 strength days, 30-min sessions and a balanced uncapped plan", async () => {
  await renderStore();

  const body = JSON.parse(
    JSON.stringify(planGenerationRequest(store.onboarding)),
  );
  expect(body.profile).toEqual({});
  expect(body.goal).toEqual({
    type: "5k",
    runDays: 4,
    strengthDays: 0,
    progression: "balanced",
    maxRunMin: null,
    targetDate: null,
    startDate: isoDate(new Date()),
    strengthSessionMinutes: 30,
  });
});

// A replace asked for by Plan's New plan is spent once the new plan is built, and the plan-complete screen's next plan
// never replaces: a stale flag can't make a later build replace a plan by accident.
test.each([
  ["a built plan", () => store.activateNewPlan("5k")],
  ["the plan-complete screen's next plan", () => store.beginNextPlan("10k")],
])("%s clears the replace-plan flag", async (_when, clearFlag) => {
  await renderStore();
  act(() => store.setOnboarding((o) => ({ ...o, replacePlan: true })));
  act(clearFlag);
  expect(store.onboarding.replacePlan).toBe(false);
});

// [A2] Plan's New plan sets the flag, then a /me reply lands (a start-up retry, or the re-read after a save): her
// answers refresh but the flag stays, so the build still replaces her plan instead of a 409 "plan exists".
test("a /me reply after New plan keeps the replace-plan flag", async () => {
  await renderStore();
  act(() => store.setOnboarding((o) => ({ ...o, replacePlan: true })));
  mockFetchMe.mockResolvedValueOnce(meReply({ age: 41 }));
  await act(async () =>
    store.setAuth({ status: "signedIn", email: "jas@example.test" }),
  );
  await act(async () => store.checkAccount());
  expect(store.onboarding.profile.age).toBe(41);
  expect(store.onboarding.replacePlan).toBe(true);
});

test("[A5] signing out while /me is still on its way keeps the settings cleared", async () => {
  await renderStore();
  const reply = pending<Me>();
  mockFetchMe.mockReturnValueOnce(reply.promise);
  await act(async () =>
    store.setAuth({ status: "signedIn", email: "jas@example.test" }),
  );
  let check!: Promise<void>;
  act(() => {
    check = store.checkAccount();
  });
  await act(async () => store.signOut());
  await act(async () => {
    reply.resolve(meReply({ units: "mi", shoeThresholdKm: 650 }));
    await check;
  });
  expect(store.settings).toEqual(seedSettings);
});

// Settings → Heart rate opens only once her saved values are known, so the sheet never fills from the empty seed.
test("settings count as loaded only once /me has landed, and not after sign out", async () => {
  await renderStore();
  const reply = pending<Me>();
  mockFetchMe.mockReturnValueOnce(reply.promise);
  await act(async () =>
    store.setAuth({ status: "signedIn", email: "jas@example.test" }),
  );
  let check!: Promise<void>;
  act(() => {
    check = store.checkAccount();
  });
  expect(store.settingsLoaded).toBe(false);

  await act(async () => {
    reply.resolve(meReply({ lthrBpm: 153, maxHrBpm: 169 }));
    await check;
  });
  expect(store.settingsLoaded).toBe(true);

  await act(async () => store.signOut());
  expect(store.settingsLoaded).toBe(false);
});

test("a second person logging in after sign out sees none of the first person's answers or day", async () => {
  await signedInWith(savedAnswers);
  replyWith(200, { state: "planned", workout: null, corosSyncedAt: null });
  await act(async () => store.loadToday());
  act(() => store.markCelebrationSeen());
  expect(store.today).not.toBeNull();

  await act(async () => store.signOut());
  replyWith(200, {
    AuthenticationResult: { IdToken: "id", RefreshToken: "r", ExpiresIn: 3600 },
  });
  mockFetchMe.mockResolvedValueOnce(meReply({ id: "sub-2", email: "b@example.test" }));
  await act(async () => store.logIn("b@example.test", "secret-pass"));

  expect(store.auth.email).toBe("b@example.test");
  expect(store.onboarding.profile).toEqual({});
  expect(store.onboarding.background).toEqual({
    ability: "getting-back",
    frequency: 1,
    injuries: ["none"],
  });
  expect(store.today).toBeNull();
  expect(store.todayLoadFailed).toBe(false);
  expect(store.celebrationSeen).toBe(false);
});

test("a Today reply that arrives after sign out is dropped", async () => {
  await signedInWith({});
  const reply = pending<Response>();
  globalThis.fetch = jest.fn(() => reply.promise) as unknown as typeof fetch;
  let load!: Promise<void>;
  act(() => {
    load = store.loadToday();
  });
  await act(async () => store.signOut());
  await act(async () => {
    reply.resolve({
      ok: true,
      status: 200,
      json: async () => ({ state: "planned", workout: null, corosSyncedAt: null }),
    } as Response);
    await load;
  });
  expect(store.today).toBeNull();
});

// A slow Today load started before a change (e.g. a move or Mark done, then its reload) must not put the old day back.
test.each([
  ["a reply", (old: ReturnType<typeof pending<Response>>) =>
    old.resolve({ ok: true, status: 200, json: async () => ({ state: "empty" }) } as Response)],
  ["a failure", (old: ReturnType<typeof pending<Response>>) => old.reject(new TypeError("Network request failed"))],
])("an older Today load whose %s lands after the newer one is ignored", async (_kind, settleOld) => {
  await signedInWith({});
  const older = pending<Response>();
  const newer = pending<Response>();
  globalThis.fetch = jest
    .fn()
    .mockReturnValueOnce(older.promise)
    .mockReturnValueOnce(newer.promise) as unknown as typeof fetch;
  let first!: Promise<void>;
  let second!: Promise<void>;
  act(() => {
    first = store.loadToday();
    second = store.loadToday();
  });
  await act(async () => {
    newer.resolve({
      ok: true,
      status: 200,
      json: async () => ({ state: "planned", workout: null, corosSyncedAt: null }),
    } as Response);
    await second;
  });
  await act(async () => {
    settleOld(older);
    await first;
  });
  expect(store.todayState).toBe("planned");
  expect(store.todayLoadFailed).toBe(false);
});

// An account check started before a save (e.g. a re-read at start) must not show the value the save replaced.
test("an older /me read that lands after a settings save keeps the saved value", async () => {
  await signedInWith({});
  const late = pending<Me>();
  mockFetchMe.mockReturnValueOnce(late.promise);
  let check!: Promise<void>;
  act(() => {
    check = store.checkAccount();
  });
  mockUpdateMe.mockResolvedValueOnce(meReply({ units: "mi" }));
  await act(async () => store.saveSettings({ units: "mi" }));

  await act(async () => {
    late.resolve(meReply({ units: "km" }));
    await check;
  });
  expect(store.settings.units).toBe("mi");
});

test("[A6] logging in loads her saved settings", async () => {
  await readyToLogIn();
  mockFetchMe.mockResolvedValueOnce(
    meReply({
      units: "mi",
      dailyReminder: true,
      reminderTime: "18:00",
      shoeThresholdKm: 700,
    }),
  );
  await act(async () => store.logIn("jas@example.test", "secret-pass"));
  expect(store.settings).toMatchObject({
    units: "mi",
    dailyReminder: true,
    shoeThresholdKm: 700,
  });
});

// /me's 409 'profile conflict': her email already belongs to another login. Not a retryable error.
const profileConflict = () => new ServerError(409, "profile conflict");

test("a 409 profile conflict on logging in signs her out and says why", async () => {
  await readyToLogIn();
  mockFetchMe.mockRejectedValueOnce(profileConflict());
  let thrown: unknown;
  await act(async () => {
    await store.logIn("jas@example.test", "secret-pass").catch((e) => {
      thrown = e;
    });
  });
  expect(thrown).toMatchObject({
    message: "This email is already linked to another Cadence login.",
  });
  expect(clearSession).toHaveBeenCalledTimes(1);
  expect(store.auth.status).toBe("signedOut");
  expect(store.settings).toEqual(seedSettings);
});

test("a 409 profile conflict on the app-start account check signs her out", async () => {
  await renderStore();
  mockFetchMe.mockRejectedValueOnce(profileConflict());
  await act(async () =>
    store.setAuth({ status: "signedIn", email: "jas@example.test" }),
  );
  await act(async () => store.checkAccount().catch(() => {}));
  expect(clearSession).toHaveBeenCalledTimes(1);
  expect(store.auth.status).toBe("signedOut");
});

// A failed /me must not leave her login saved behind Login (the next start would open her account for whoever
// opens the app); only the sign-up's code screen keeps it offline, to go on to onboarding.
test.each([
  ["a server error clears the login", () => new ServerError(503), {}, 1],
  ["being offline on Login clears the login", offline, {}, 1],
  ["being offline on the sign-up's code screen keeps the login", offline, { keepLoginOffline: true }, 0],
])("a failed /me on logging in: %s", async (_case, error, options, cleared) => {
  await readyToLogIn();
  mockFetchMe.mockRejectedValueOnce(error());
  let thrown: unknown;
  await act(async () => {
    await store.logIn("jas@example.test", "secret-pass", options).catch((e) => {
      thrown = e;
    });
  });
  expect(thrown).toBeInstanceOf(Error);
  expect(clearSession).toHaveBeenCalledTimes(cleared);
  expect(store.auth.status).not.toBe("signedIn");
});

test("a sign-out still clearing when the next person logs in can't clear or revoke their login", async () => {
  await signedInWith({});
  notifications.getPermissionsAsync.mockResolvedValueOnce(permission("granted"));
  const forget = pending<void>();
  mockForgetPhonePushToken.mockReturnValueOnce(forget.promise);
  const order: string[] = [];
  jest.mocked(clearSession).mockImplementationOnce(async (lastCalls) => {
    await lastCalls?.();
    order.push("A cleared");
  });
  jest.mocked(saveSession).mockImplementationOnce(async (email) => {
    order.push(`${email} saved`);
  });
  let signingOut!: Promise<void>;
  act(() => {
    signingOut = store.signOut();
  });

  replyWith(200, {
    AuthenticationResult: { IdToken: "id", RefreshToken: "r", ExpiresIn: 3600 },
  });
  mockFetchMe.mockResolvedValueOnce(meReply({ id: "sub-2", email: "b@example.test" }));
  let loggingIn!: Promise<void>;
  act(() => {
    loggingIn = store.logIn("b@example.test", "secret-pass");
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(saveSession).not.toHaveBeenCalled();

  await act(async () => {
    forget.resolve();
    await Promise.all([signingOut, loggingIn]);
  });
  expect(order).toEqual(["A cleared", "b@example.test saved"]);
  expect(store.auth).toMatchObject({ status: "signedIn", email: "b@example.test" });
});

test("the first person's /me arriving after the next person logged in keeps the next person's email", async () => {
  await renderStore();
  const late = pending<Me>();
  mockFetchMe.mockReturnValueOnce(late.promise);
  await act(async () =>
    store.setAuth({ status: "signedIn", email: "a@example.test" }),
  );
  let check!: Promise<void>;
  act(() => {
    check = store.checkAccount();
  });
  await act(async () => store.signOut());
  replyWith(200, {
    AuthenticationResult: { IdToken: "id", RefreshToken: "r", ExpiresIn: 3600 },
  });
  mockFetchMe.mockResolvedValueOnce(meReply({ id: "sub-2", email: "b@example.test" }));
  await act(async () => store.logIn("b@example.test", "secret-pass"));

  await act(async () => {
    late.resolve(meReply({ email: "a@example.test", units: "mi" }));
    await check;
  });
  expect(store.auth.email).toBe("b@example.test");
  expect(store.settings.units).toBe("km");
});

test("an account check made offline tries /me again until it reaches the server", async () => {
  jest.useFakeTimers();
  try {
    await renderStore();
    mockFetchMe
      .mockRejectedValueOnce(offline())
      .mockResolvedValueOnce(meReply({ units: "mi" }));
    await act(async () =>
      store.setAuth({ status: "signedIn", email: "jas@example.test" }),
    );
    let check!: Promise<void>;
    await act(async () => {
      check = store.checkAccount({ untilOnline: true });
    });
    expect(mockFetchMe).toHaveBeenCalledTimes(1);

    await act(async () => {
      await jest.advanceTimersByTimeAsync(5000);
      await check;
    });
    expect(mockFetchMe).toHaveBeenCalledTimes(2);
    expect(store.settings.units).toBe("mi");
  } finally {
    jest.useRealTimers();
  }
});

test("an app start made offline loads her settings once it's back online", async () => {
  jest.useFakeTimers();
  try {
    jest.mocked(restoreSession).mockResolvedValueOnce({ email: "jas@example.test" });
    mockFetchMe
      .mockRejectedValueOnce(offline())
      .mockResolvedValueOnce(meReply({ units: "mi", reminderTime: "07:15" }));
    await act(async () => {
      TestRenderer.create(
        <StoreProvider>
          <Index />
          <Probe />
        </StoreProvider>,
      );
    });
    expect(store.settings.units).toBe("km");

    await act(async () => {
      await jest.advanceTimersByTimeAsync(5000);
    });
    expect(store.settings).toMatchObject({ units: "mi", reminderTime: "7:15 AM" });
  } finally {
    jest.useRealTimers();
  }
});

test("a /me that failed with a server error at start is tried again once Today loads", async () => {
  await renderStore();
  mockFetchMe
    .mockRejectedValueOnce(new ServerError(503))
    .mockResolvedValueOnce(meReply({ units: "mi" }));
  await act(async () =>
    store.setAuth({ status: "signedIn", email: "jas@example.test" }),
  );
  await act(async () => store.checkAccount({ untilOnline: true }));
  expect(store.settings.units).toBe("km");

  replyWith(200, { state: "planned", workout: null, corosSyncedAt: null });
  await act(async () => store.loadToday());

  expect(mockFetchMe).toHaveBeenCalledTimes(2);
  expect(store.settings.units).toBe("mi");
  replyWith(200, { state: "planned", workout: null, corosSyncedAt: null });
  await act(async () => store.loadToday());
  expect(mockFetchMe).toHaveBeenCalledTimes(2);
});

test("a settings save before /me has loaded sends nothing and fetches /me again", async () => {
  await renderStore();
  mockFetchMe
    .mockRejectedValueOnce(new ServerError(503))
    .mockResolvedValueOnce(meReply({ dailyReminder: false, reminderTime: "07:15" }));
  await act(async () =>
    store.setAuth({ status: "signedIn", email: "jas@example.test" }),
  );
  await act(async () => store.checkAccount());

  await act(async () => store.saveSettings({ dailyReminder: true }));

  expect(mockUpdateMe).not.toHaveBeenCalled();
  expect(alert).toHaveBeenCalledWith("Couldn't save", "Check your connection and try again.");
  expect(mockFetchMe).toHaveBeenCalledTimes(2);
  expect(store.settings).toMatchObject({ dailyReminder: false, reminderTime: "7:15 AM" });
});

test("an account check without untilOnline gives up offline", async () => {
  await renderStore();
  mockFetchMe.mockRejectedValueOnce(offline());
  await act(async () =>
    store.setAuth({ status: "signedIn", email: "jas@example.test" }),
  );
  await act(async () => store.checkAccount());
  expect(mockFetchMe).toHaveBeenCalledTimes(1);
  expect(store.auth.status).toBe("signedIn");
});

test("[A1] a change shows straight away, saves as the server change, and keeps the saved value", async () => {
  await signedInWith({});
  const reply = pending<Me>();
  mockUpdateMe.mockReturnValueOnce(reply.promise);

  let save!: Promise<void>;
  act(() => {
    save = store.saveSettings({ dailyReminder: true });
  });
  expect(store.settings.dailyReminder).toBe(true);
  expect(mockUpdateMe).toHaveBeenCalledWith({ reminderTime: "18:00" });

  await act(async () => {
    reply.resolve(meReply({ dailyReminder: true, reminderTime: "18:00" }));
    await save;
  });
  expect(store.settings).toMatchObject({
    dailyReminder: true,
    reminderTime: "6:00 PM",
  });
  expect(alert).not.toHaveBeenCalled();
});

test("[A2] a failed save puts back only the setting it changed, and tells her", async () => {
  await signedInWith({ shoeThresholdKm: 500 });
  const units = pending<Me>();
  const shoe = pending<Me>();
  mockUpdateMe
    .mockReturnValueOnce(units.promise)
    .mockReturnValueOnce(shoe.promise);

  let saves!: Promise<void>[];
  act(() => {
    saves = [
      store.saveSettings({ units: "mi" }),
      store.saveSettings({ shoeThresholdKm: 650 }),
    ];
  });
  await act(async () => {
    shoe.resolve(meReply({ shoeThresholdKm: 650 }));
    units.reject(offline());
    await Promise.all(saves);
  });

  expect(store.settings).toMatchObject({ units: "km", shoeThresholdKm: 650 });
  expect(alert).toHaveBeenCalledWith(
    "Couldn't save",
    "Check your connection and try again.",
  );
  expect(store.auth.status).toBe("signedIn");
});

test.each([
  ["saved, its reply lost", "mi"],
  ["not saved", "km"],
])("a failed save re-reads /me so Settings shows what the server holds: %s", async (_case, held) => {
  await signedInWith({ units: "km" });
  mockUpdateMe.mockRejectedValueOnce(new ServerError(504));
  mockFetchMe.mockResolvedValueOnce(meReply({ units: held }));

  await act(async () => store.saveSettings({ units: "mi" }));
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  expect(mockFetchMe).toHaveBeenCalledTimes(2);
  expect(store.settings.units).toBe(held);
  expect(alert).toHaveBeenCalledWith("Couldn't save", "Check your connection and try again.");
});

test("a failed save whose re-read fails offline re-reads /me on the next Today load", async () => {
  await signedInWith({ units: "km" });
  mockUpdateMe.mockRejectedValueOnce(offline());

  await act(async () => store.saveSettings({ units: "mi" }));
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(mockFetchMe).toHaveBeenCalledTimes(2);
  expect(store.settings.units).toBe("km");

  // The save had landed with its reply lost.
  mockFetchMe.mockResolvedValueOnce(meReply({ units: "mi" }));
  replyWith(200, { state: "planned", workout: null, corosSyncedAt: null });
  await act(async () => store.loadToday());
  expect(mockFetchMe).toHaveBeenCalledTimes(3);
  expect(store.settings.units).toBe("mi");

  replyWith(200, { state: "planned", workout: null, corosSyncedAt: null });
  await act(async () => store.loadToday());
  expect(mockFetchMe).toHaveBeenCalledTimes(3);
});

test.each([
  [
    "the older save succeeds",
    (a: ReturnType<typeof pending<Me>>) => a.resolve(meReply({ units: "mi" })),
  ],
  [
    "the older save fails",
    (a: ReturnType<typeof pending<Me>>) => a.reject(offline()),
  ],
])(
  "[A3] km→mi then mi→km: %s, the second save is sent only after it, and server and screen end on km",
  async (_case, settleOld) => {
    await signedInWith({ units: "km" });
    const a = pending<Me>();
    const b = pending<Me>();
    mockUpdateMe.mockReturnValueOnce(a.promise).mockReturnValueOnce(b.promise);

    let saves!: Promise<void>[];
    act(() => {
      saves = [store.saveSettings({ units: "mi" })];
    });
    act(() => {
      saves.push(store.saveSettings({ units: "km" }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(mockUpdateMe.mock.calls).toEqual([[{ units: "mi" }]]);

    await act(async () => {
      settleOld(a);
      await saves[0];
    });
    expect(store.settings.units).toBe("km");
    expect(mockUpdateMe).toHaveBeenLastCalledWith({ units: "km" });

    await act(async () => {
      b.resolve(meReply({ units: "km" }));
      await saves[1];
    });
    expect(mockUpdateMe).toHaveBeenCalledTimes(2);
    expect(store.settings.units).toBe("km");
  },
);

test("a save still waiting its turn when she signs out is never sent", async () => {
  await signedInWith({ units: "km" });
  const a = pending<Me>();
  mockUpdateMe.mockReturnValueOnce(a.promise);
  let saves!: Promise<void>[];
  act(() => {
    saves = [store.saveSettings({ units: "mi" }), store.saveSettings({ shoeThresholdKm: 650 })];
  });
  await act(async () => store.signOut());
  await act(async () => {
    a.resolve(meReply({ units: "mi" }));
    await Promise.all(saves);
  });
  expect(mockUpdateMe).toHaveBeenCalledTimes(1);
  expect(store.settings).toEqual(seedSettings);
});

test.each([
  ["the login is refused", () => new ServerError(403)],
  ["her email is on another login", () => new ServerError(409, "profile conflict")],
  ["the login has expired", () => new AuthError("signedOut", "Signed out")],
])(
  "[A4] a save when %s signs her out instead of showing an error",
  async (_case, error) => {
    await signedInWith({ units: "km" });
    mockUpdateMe.mockRejectedValueOnce(error());

    await act(async () => store.saveSettings({ units: "mi" }));

    expect(store.auth.status).toBe("signedOut");
    expect(clearSession).toHaveBeenCalled();
    expect(store.settings).toEqual(seedSettings);
    expect(alert).not.toHaveBeenCalled();
  },
);

test("[A4] a save that comes back after sign out does not fill her settings back in", async () => {
  await signedInWith({ units: "km" });
  const reply = pending<Me>();
  mockUpdateMe.mockReturnValueOnce(reply.promise);
  let save!: Promise<void>;
  act(() => {
    save = store.saveSettings({ units: "mi" });
  });
  await act(async () => store.signOut());
  await act(async () => {
    reply.resolve(meReply({ units: "mi" }));
    await save;
  });
  expect(store.settings).toEqual(seedSettings);
});

test("[A3] a newer watch sync that Today reads also shows in Settings, without restarting the app", async () => {
  // The app opened before last night's check, so /me had the night before's sync.
  await signedInWith({ corosSyncedAt: "2026-11-28T11:04:00+00:00" });
  replyWith(200, {
    state: "planned",
    workout: null,
    corosSyncedAt: "2026-11-29T11:04:00+00:00",
  });

  await act(async () => store.loadToday());

  expect(store.today).toMatchObject({
    corosSyncedAt: "2026-11-29T11:04:00+00:00",
  });
  expect(store.settings.corosSyncedAt).toBe("2026-11-29T11:04:00+00:00");
});

// [A3] Settings says "Sending…" from /me, then follows Today's re-check, so it clears once the build's sync ends.
test.each([
  ["the sync ended", { watchSyncPending: false }, false],
  ["a reply without the flag", {}, false],
  ["the sync still running", { watchSyncPending: true }, true],
])("a new plan's pending watch sync from /me shows in Settings until Today reads %s", async (_case, flag, shown) => {
  await signedInWith({ watchSyncPending: true });
  expect(store.settings.watchSyncPending).toBe(true);
  replyWith(200, { state: "planned", workout: null, corosSyncedAt: null, ...flag });

  await act(async () => store.loadToday());

  expect(store.settings.watchSyncPending).toBe(shown);
});

test.each([
  ["a Today reply with no plan", 200, { state: "empty" }],
  ["a Today reload that fails", 500, { message: "boom" }],
])(
  "[A4] %s keeps the watch sync time Settings already has",
  async (_case, status, body) => {
    await signedInWith({ corosSyncedAt: "2026-11-29T11:04:00+00:00" });
    replyWith(status, body);

    await act(async () => store.loadToday());

    expect(store.settings.corosSyncedAt).toBe("2026-11-29T11:04:00+00:00");
  },
);

test.each([
  ["she allows notifications", permission("granted"), [[PUSH_TOKEN]], false],
  ["she refuses notifications", permission("denied"), [], true],
])(
  "turning the reminder on asks iOS and registers the phone: %s",
  async (_case, answer, saved, warned) => {
    await signedInWith({});
    notifications.getPermissionsAsync.mockResolvedValueOnce(
      permission("undetermined"),
    );
    notifications.requestPermissionsAsync.mockResolvedValueOnce(answer);
    mockUpdateMe.mockResolvedValueOnce(
      meReply({ dailyReminder: true, reminderTime: "18:00" }),
    );

    await act(async () => store.saveSettings({ dailyReminder: true }));

    expect(mockSavePushToken.mock.calls).toEqual(saved);
    expect(alert).toHaveBeenCalledTimes(warned ? 1 : 0);
    expect(store.settings.dailyReminder).toBe(true); // a refused prompt leaves the switch as saved
  },
);

test.each([
  // (what happens to the save, iOS asked and the phone registered)
  ["saved with its reply lost: the re-read shows it on", new ServerError(504), true],
  ["refused login: signed out, nothing asked", new AuthError("signedOut", "Log in again."), false],
])("turning the reminder on when the save fails: %s", async (_case, error, asked) => {
  await signedInWith({ dailyReminder: false });
  jest.clearAllMocks(); // the sign-in's own quiet registration
  notifications.getPermissionsAsync.mockResolvedValueOnce(permission("undetermined"));
  notifications.requestPermissionsAsync.mockResolvedValueOnce(permission("granted"));
  mockUpdateMe.mockRejectedValueOnce(error);
  mockFetchMe.mockResolvedValueOnce(meReply({ dailyReminder: true, reminderTime: "18:00" }));

  await act(async () => store.saveSettings({ dailyReminder: true }));
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  expect(notifications.requestPermissionsAsync).toHaveBeenCalledTimes(asked ? 1 : 0);
  expect(mockSavePushToken.mock.calls).toEqual(asked ? [[PUSH_TOKEN]] : []);
});

// Reminder off too: saving the token takes it off whoever used this phone before (an offline sign-out leaves it there).
test.each([
  [
    "on, already allowed: refreshes the token",
    true,
    permission("granted"),
    [[PUSH_TOKEN]],
  ],
  [
    "off, already allowed: still moves the token to her account",
    false,
    permission("granted"),
    [[PUSH_TOKEN]],
  ],
  ["on, not asked yet: no prompt at start-up", true, permission("undetermined"), []],
])("a restart with the reminder %s", async (_case, dailyReminder, now, saved) => {
  notifications.getPermissionsAsync.mockResolvedValueOnce(now);

  await signedInWith({ dailyReminder, reminderTime: "18:00" });

  expect(notifications.requestPermissionsAsync).not.toHaveBeenCalled();
  expect(mockSavePushToken.mock.calls).toEqual(saved);
});

test("sign out empties the keychain before reminders stop, and a login meanwhile keeps the new login", async () => {
  const realSession: typeof import("@/auth/session") = jest.requireActual("@/auth/session");
  jest.mocked(clearSession).mockImplementationOnce(realSession.clearSession);
  jest.mocked(saveSession).mockImplementationOnce(realSession.saveSession);
  await signedInWith({});
  await realSession.saveSession("a@example.test", { idToken: "id-a", refreshToken: "refresh-a", expiresIn: 3600 });
  notifications.getPermissionsAsync.mockResolvedValueOnce(permission("granted"));
  const forget = pending<void>();
  mockForgetPhonePushToken.mockReturnValueOnce(forget.promise);

  let signingOut!: Promise<void>;
  act(() => {
    signingOut = store.signOut();
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  // Killed now, the next start opens Login, not her account.
  expect(mockForgetPhonePushToken.mock.calls).toEqual([[PUSH_TOKEN]]);
  expect(mockSavePushToken).not.toHaveBeenCalledWith(null);
  await expect(realSession.restoreSession()).resolves.toBeNull();

  replyWith(200, {
    AuthenticationResult: { IdToken: "id-b", RefreshToken: "refresh-b", ExpiresIn: 3600 },
  });
  mockFetchMe.mockResolvedValueOnce(meReply({ id: "sub-2", email: "b@example.test" }));
  let loggingIn!: Promise<void>;
  act(() => {
    loggingIn = store.logIn("b@example.test", "secret-pass");
  });
  await act(async () => {
    forget.reject(offline());
    await Promise.all([signingOut, loggingIn]);
  });

  await expect(realSession.restoreSession()).resolves.toEqual({ email: "b@example.test" });
  await expect(realSession.getIdToken()).resolves.toBe("id-b");
  expect(store.auth).toMatchObject({ status: "signedIn", email: "b@example.test" });
});

test("[A8] a fresh sign-in with the reminder off still saves an allowed phone token without prompting", async () => {
  await readyToLogIn();
  notifications.getPermissionsAsync.mockResolvedValueOnce(
    permission("granted"),
  );
  mockFetchMe.mockResolvedValueOnce(meReply({ dailyReminder: false }));

  await act(async () => store.logIn("jas@example.test", "secret-pass"));

  expect(notifications.requestPermissionsAsync).not.toHaveBeenCalled();
  expect(mockSavePushToken.mock.calls).toEqual([[PUSH_TOKEN]]);
});

test.each([
  // (what happens, the change, how the save goes)
  [
    "only units change",
    { units: "mi" as const },
    () => mockUpdateMe.mockResolvedValueOnce(meReply({ units: "mi" })),
  ],
  [
    "turning the reminder off",
    { dailyReminder: false },
    () => mockUpdateMe.mockResolvedValueOnce(meReply({})),
  ],
])(
  "[A9] no iOS prompt and no phone registered when %s",
  async (_case, change, reply) => {
    await signedInWith({});
    jest.clearAllMocks(); // the sign-in's own quiet registration
    reply();

    await act(async () => store.saveSettings(change));

    expect(notifications.getPermissionsAsync).not.toHaveBeenCalled();
    expect(notifications.requestPermissionsAsync).not.toHaveBeenCalled();
    expect(mockSavePushToken).not.toHaveBeenCalled();
  },
);

test("[A10] no push token on this phone (e.g. a simulator) keeps the reminder on with no warning", async () => {
  await signedInWith({});
  notifications.getPermissionsAsync.mockResolvedValueOnce(
    permission("granted"),
  );
  notifications.getExpoPushTokenAsync.mockRejectedValueOnce(
    new Error("no APNs token"),
  );
  mockUpdateMe.mockResolvedValueOnce(
    meReply({ dailyReminder: true, reminderTime: "18:00" }),
  );

  await act(async () => store.saveSettings({ dailyReminder: true }));

  expect(store.settings.dailyReminder).toBe(true);
  expect(alert).not.toHaveBeenCalled();
  expect(mockSavePushToken).not.toHaveBeenCalled();
});

test("a picked reminder time is saved, and turning the switch off and on again keeps it", async () => {
  await signedInWith({ dailyReminder: true, reminderTime: "18:00" });

  mockUpdateMe.mockResolvedValueOnce(
    meReply({ dailyReminder: true, reminderTime: "07:15" }),
  );
  await act(async () => store.saveSettings({ reminderTime: "7:15 AM" }));
  expect(mockUpdateMe).toHaveBeenLastCalledWith({ reminderTime: "07:15" });
  expect(store.settings).toMatchObject({
    dailyReminder: true,
    reminderTime: "7:15 AM",
  });

  mockUpdateMe.mockResolvedValueOnce(
    meReply({ dailyReminder: false, reminderTime: "07:15" }),
  );
  await act(async () => store.saveSettings({ dailyReminder: false }));
  expect(store.settings).toMatchObject({
    dailyReminder: false,
    reminderTime: "7:15 AM",
  });
  mockUpdateMe.mockResolvedValueOnce(
    meReply({ dailyReminder: true, reminderTime: "07:15" }),
  );
  await act(async () => store.saveSettings({ dailyReminder: true }));

  expect(mockUpdateMe).toHaveBeenLastCalledWith({ reminderTime: "07:15" });
  expect(store.settings).toMatchObject({
    dailyReminder: true,
    reminderTime: "7:15 AM",
  });
  expect(alert).not.toHaveBeenCalled();
});

test("after a restart with the reminder off, turning it on keeps the time she picked", async () => {
  // The server keeps her time while the reminder is off.
  await signedInWith({ dailyReminder: false, reminderTime: "07:15" });
  expect(store.settings).toMatchObject({
    dailyReminder: false,
    reminderTime: "7:15 AM",
  });

  mockUpdateMe.mockResolvedValueOnce(
    meReply({ dailyReminder: true, reminderTime: "07:15" }),
  );
  await act(async () => store.saveSettings({ dailyReminder: true }));

  expect(mockUpdateMe).toHaveBeenLastCalledWith({ reminderTime: "07:15" });
  expect(store.settings).toMatchObject({
    dailyReminder: true,
    reminderTime: "7:15 AM",
  });
});

/** PATCH /me as the server applies it: a null time turns the reminder off and keeps the time. */
function applyPatch(server: Me, patch: SettingsChange): Me {
  const next = { ...server, ...patch };
  if (patch.reminderTime === null) return { ...next, dailyReminder: false, reminderTime: server.reminderTime };
  if (patch.reminderTime !== undefined) next.dailyReminder = true;
  return next;
}

const saved = (s: SettingsState) => ({
  units: s.units,
  dailyReminder: s.dailyReminder,
  reminderTime: s.reminderTime,
  shoeThresholdKm: s.shoeThresholdKm,
});

const settingsPairs: [string, Partial<SettingsState>, Partial<SettingsState>][] = [
  ["reminder on, then a time picked", { dailyReminder: true }, { reminderTime: "7:00 AM" }],
  ["reminder on, then off", { dailyReminder: true }, { dailyReminder: false }],
  ["reminder on, then units", { dailyReminder: true }, { units: "mi" }],
  ["units km→mi, then mi→km", { units: "mi" }, { units: "km" }],
  ["shoe 650, then 700", { shoeThresholdKm: 650 }, { shoeThresholdKm: 700 }],
  ["units, then shoe", { units: "mi" }, { shoeThresholdKm: 650 }],
];
const outcomes: [string, boolean, boolean][] = [
  ["the first fails, the second saves", false, true],
  ["the first saves, the second fails", true, false],
  ["both save", true, true],
  ["both fail", false, false],
];
test.each(
  settingsPairs.flatMap(([pair, first, second]) =>
    outcomes.map(([order, firstOk, secondOk]) => [pair, order, first, second, firstOk, secondOk] as const),
  ),
)("two settings saves (%s; %s) end with the screen showing what the server saved", async (_pair, _order, first, second, firstOk, secondOk) => {
  let server = meReply({ dailyReminder: false, reminderTime: "18:00", shoeThresholdKm: 500 });
  await signedInWith(server);
  // A failed save's re-read sees what the server holds.
  mockFetchMe.mockImplementation(async () => server);
  const calls: { patch: SettingsChange; reply: ReturnType<typeof pending<Me>> }[] = [];
  mockUpdateMe.mockImplementation((patch) => {
    const reply = pending<Me>();
    calls.push({ patch, reply });
    return reply.promise;
  });

  let saves!: Promise<void>[];
  act(() => {
    saves = [store.saveSettings(first)];
  });
  act(() => {
    saves.push(store.saveSettings(second));
  });
  for (const [i, ok] of [firstOk, secondOk].entries()) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
      const { patch, reply } = calls[i];
      if (ok) {
        server = applyPatch(server, patch);
        reply.resolve(server);
      } else {
        reply.reject(offline());
      }
      await saves[i];
    });
  }

  expect(calls).toHaveLength(2);
  expect(saved(store.settings)).toEqual(saved(settingsFromMe(server, seedSettings)));
});

test("a reminder turned on whose reply arrives after sign out doesn't register the phone", async () => {
  await signedInWith({});
  jest.clearAllMocks(); // the sign-in's own quiet registration
  const reply = pending<Me>();
  mockUpdateMe.mockReturnValueOnce(reply.promise);
  let save!: Promise<void>;
  act(() => {
    save = store.saveSettings({ dailyReminder: true });
  });
  await act(async () => store.signOut());
  jest.clearAllMocks(); // sign out's own token removal
  await act(async () => {
    reply.resolve(meReply({ dailyReminder: true, reminderTime: "18:00" }));
    await save;
  });
  expect(notifications.getPermissionsAsync).not.toHaveBeenCalled();
  expect(mockSavePushToken).not.toHaveBeenCalled();
});
