import * as SecureStore from 'expo-secure-store';
import { clearSession, getIdToken, restoreSession } from '@/auth/session';
import { failToConnect, replyWith, restoreFetch } from '@/test-support/cognito';

jest.mock('@/config', () => require('@/test-support/cognito').testConfigModule);
jest.mock('expo-secure-store', () => require('@/test-support/secureStore').secureStoreModule);

afterEach(restoreFetch);

async function storeLogin() {
  await SecureStore.setItemAsync('cadence.refreshToken', 'stored-refresh-token');
  await SecureStore.setItemAsync('cadence.email', 'jas@example.com');
}

test('sign out revokes the login with Cognito and forgets it on the phone even when offline', async () => {
  await storeLogin();
  const fake = failToConnect();

  await expect(clearSession()).resolves.toBeUndefined();

  await expect(restoreSession()).resolves.toBeNull();
  expect(await SecureStore.getItemAsync('cadence.email')).toBeNull();
  const [, init] = fake.mock.calls[0];
  expect(init.headers['X-Amz-Target']).toBe('AWSCognitoIdentityProviderService.RevokeToken');
  expect(JSON.parse(init.body)).toEqual({ ClientId: 'test-client', Token: 'stored-refresh-token' });
});

test("sign out's last calls run with the keychain already empty, still as her login, and nothing after", async () => {
  await storeLogin();
  const fake = replyWith(200, { AuthenticationResult: { IdToken: 'fresh-id-token', ExpiresIn: 3600 } });
  let keychainDuringLastCalls: unknown = 'not run';
  let idToken = '';

  await clearSession(async () => {
    keychainDuringLastCalls = await restoreSession();
    idToken = await getIdToken(true);
  });

  expect(keychainDuringLastCalls).toBeNull();
  expect(idToken).toBe('fresh-id-token');
  expect(JSON.parse(fake.mock.calls[0][1].body).AuthParameters).toEqual({ REFRESH_TOKEN: 'stored-refresh-token' });
  await expect(getIdToken()).rejects.toMatchObject({ kind: 'signedOut' });
});
