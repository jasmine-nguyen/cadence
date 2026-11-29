import * as SecureStore from 'expo-secure-store';
import { clearSession, restoreSession } from '@/auth/session';

jest.mock('@/config', () => ({
  cadenceConfig: { region: 'ap-southeast-2', userPoolClientId: 'test-client', apiUrl: '', userPoolId: 'ap-southeast-2_test' },
}));

// The iOS keychain, kept in memory.
jest.mock('expo-secure-store', () => {
  const items = new Map<string, string>();
  return {
    setItemAsync: async (key: string, value: string) => void items.set(key, value),
    getItemAsync: async (key: string) => items.get(key) ?? null,
    deleteItemAsync: async (key: string) => void items.delete(key),
  };
});

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

test('sign out revokes the login with Cognito and forgets it on the phone even when offline', async () => {
  await SecureStore.setItemAsync('cadence.refreshToken', 'stored-refresh-token');
  await SecureStore.setItemAsync('cadence.email', 'jas@example.com');
  const fake = jest.fn().mockRejectedValue(new TypeError('Network request failed'));
  globalThis.fetch = fake as unknown as typeof fetch;

  await expect(clearSession()).resolves.toBeUndefined();

  await expect(restoreSession()).resolves.toBeNull();
  expect(await SecureStore.getItemAsync('cadence.email')).toBeNull();
  const [, init] = fake.mock.calls[0];
  expect(init.headers['X-Amz-Target']).toBe('AWSCognitoIdentityProviderService.RevokeToken');
  expect(JSON.parse(init.body)).toEqual({ ClientId: 'test-client', Token: 'stored-refresh-token' });
});
