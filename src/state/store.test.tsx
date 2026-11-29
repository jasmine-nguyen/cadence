import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { Alert } from 'react-native';
import { AuthError, OFFLINE_MESSAGE } from '@/auth/cognito';
import { clearSession } from '@/auth/session';
import { fetchMe, Me, ServerError, updateMe } from '@/api/server';
import { seedSettings } from '@/state/data';
import { StoreProvider, useStore } from '@/state/store';

jest.mock('@/config', () => ({
  cadenceConfig: { region: 'ap-southeast-2', userPoolClientId: 'test-client', apiUrl: '', userPoolId: 'ap-southeast-2_test' },
}));
jest.mock('@/auth/session', () => ({
  clearSession: jest.fn(async () => {}),
  saveSession: jest.fn(async () => {}),
  getIdToken: jest.fn(async () => 'id-token'),
  restoreSession: jest.fn(async () => null),
}));
jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchMe: jest.fn(),
  updateMe: jest.fn(),
}));

const mockFetchMe = fetchMe as jest.MockedFunction<typeof fetchMe>;
const mockUpdateMe = updateMe as jest.MockedFunction<typeof updateMe>;

function me(settings: Partial<Me> = {}): Me {
  return {
    id: 'sub-1',
    email: 'jas@example.test',
    timezone: null,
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

/** A reply the test settles by hand, to put replies in any order. */
function pending<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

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
  mockFetchMe.mockResolvedValueOnce(me(saved));
  await act(async () => store.setAuth({ status: 'signedIn', email: 'jas@example.test' }));
  await act(async () => store.checkAccount());
}

let alert: jest.SpyInstance;
beforeEach(() => {
  jest.clearAllMocks();
  alert = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
});

const offline = () => new AuthError('offline', OFFLINE_MESSAGE);

test('[A5] a restart loads her saved settings from /me, and sign out puts the empty-profile values back', async () => {
  await signedInWith({ units: 'mi', reminderTime: '18:00', shoeThresholdKm: 650 });
  expect(store.settings).toEqual({ ...seedSettings, units: 'mi', dailyReminder: true, shoeThresholdKm: 650 });

  await act(async () => store.signOut());
  expect(store.settings).toEqual(seedSettings);
  expect(clearSession).toHaveBeenCalledTimes(1);
});

test('[A5] signing out while /me is still on its way keeps the settings cleared', async () => {
  await renderStore();
  const reply = pending<Me>();
  mockFetchMe.mockReturnValueOnce(reply.promise);
  await act(async () => store.setAuth({ status: 'signedIn', email: 'jas@example.test' }));
  let check!: Promise<void>;
  act(() => {
    check = store.checkAccount();
  });
  await act(async () => store.signOut());
  await act(async () => {
    reply.resolve(me({ units: 'mi', shoeThresholdKm: 650 }));
    await check;
  });
  expect(store.settings).toEqual(seedSettings);
});

test('[A6] logging in loads her saved settings', async () => {
  await renderStore();
  const fetchSpy = jest.spyOn(globalThis, 'fetch' as never).mockResolvedValue({
    ok: true,
    json: async () => ({ AuthenticationResult: { IdToken: 'id', RefreshToken: 'r', ExpiresIn: 3600 } }),
  } as never);
  mockFetchMe.mockResolvedValueOnce(me({ units: 'mi', reminderTime: '18:00', shoeThresholdKm: 700 }));
  await act(async () => store.logIn('jas@example.test', 'secret-pass'));
  expect(store.settings).toMatchObject({ units: 'mi', dailyReminder: true, shoeThresholdKm: 700 });
  fetchSpy.mockRestore();
});

test('[A1] a change shows straight away, saves as the server change, and keeps the saved value', async () => {
  await signedInWith({});
  const reply = pending<Me>();
  mockUpdateMe.mockReturnValueOnce(reply.promise);

  let save!: Promise<void>;
  act(() => {
    save = store.saveSettings({ dailyReminder: true });
  });
  expect(store.settings.dailyReminder).toBe(true);
  expect(mockUpdateMe).toHaveBeenCalledWith({ reminderTime: '18:00' });

  await act(async () => {
    reply.resolve(me({ reminderTime: '18:00' }));
    await save;
  });
  expect(store.settings).toMatchObject({ dailyReminder: true, reminderTime: '6:00 PM' });
  expect(alert).not.toHaveBeenCalled();
});

test('[A2] a failed save puts back only the setting it changed, and tells her', async () => {
  await signedInWith({ shoeThresholdKm: 500 });
  const units = pending<Me>();
  const shoe = pending<Me>();
  mockUpdateMe.mockReturnValueOnce(units.promise).mockReturnValueOnce(shoe.promise);

  let saves!: Promise<void>[];
  act(() => {
    saves = [store.saveSettings({ units: 'mi' }), store.saveSettings({ shoeThresholdKm: 650 })];
  });
  await act(async () => {
    shoe.resolve(me({ shoeThresholdKm: 650 }));
    units.reject(offline());
    await Promise.all(saves);
  });

  expect(store.settings).toMatchObject({ units: 'km', shoeThresholdKm: 650 });
  expect(alert).toHaveBeenCalledWith("Couldn't save", 'Check your connection and try again.');
  expect(store.auth.status).toBe('signedIn');
});

test.each([
  ['the older reply succeeds last', (a: ReturnType<typeof pending<Me>>) => a.resolve(me({ units: 'mi' }))],
  ['the older save fails last', (a: ReturnType<typeof pending<Me>>) => a.reject(offline())],
])('[A3] km→mi then mi→km: %s, and the screen still ends on km', async (_case, settleOld) => {
  await signedInWith({ units: 'km' });
  const a = pending<Me>();
  const b = pending<Me>();
  mockUpdateMe.mockReturnValueOnce(a.promise).mockReturnValueOnce(b.promise);

  let saves!: Promise<void>[];
  act(() => {
    saves = [store.saveSettings({ units: 'mi' })];
  });
  act(() => {
    saves.push(store.saveSettings({ units: 'km' }));
  });
  await act(async () => {
    b.resolve(me({ units: 'km' }));
    await saves[1];
  });
  await act(async () => {
    settleOld(a);
    await saves[0];
  });

  expect(store.settings.units).toBe('km');
});

test.each([
  ['the login is refused', () => new ServerError(403)],
  ['the login has expired', () => new AuthError('signedOut', 'Signed out')],
])('[A4] a save when %s signs her out instead of showing an error', async (_case, error) => {
  await signedInWith({ units: 'km' });
  mockUpdateMe.mockRejectedValueOnce(error());

  await act(async () => store.saveSettings({ units: 'mi' }));

  expect(store.auth.status).toBe('signedOut');
  expect(clearSession).toHaveBeenCalled();
  expect(store.settings).toEqual(seedSettings);
  expect(alert).not.toHaveBeenCalled();
});

test('[A4] a save that comes back after sign out does not fill her settings back in', async () => {
  await signedInWith({ units: 'km' });
  const reply = pending<Me>();
  mockUpdateMe.mockReturnValueOnce(reply.promise);
  let save!: Promise<void>;
  act(() => {
    save = store.saveSettings({ units: 'mi' });
  });
  await act(async () => store.signOut());
  await act(async () => {
    reply.resolve(me({ units: 'mi' }));
    await save;
  });
  expect(store.settings).toEqual(seedSettings);
});
