import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { AuthError, OFFLINE_MESSAGE } from '@/auth/cognito';
import { restoreSession } from '@/auth/session';
// The emailed-code screen (Expo Router owns app/, so its test lives here with the login it checks).
import Verify from '../../app/login/verify';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
const mockReplace = jest.fn();
jest.mock('expo-router', () => ({
  useRouter: () => ({ replace: mockReplace, back: jest.fn() }),
  useLocalSearchParams: () => ({ purpose: 'signup' }),
}));
jest.mock('@/auth/cognito', () => ({ ...jest.requireActual('@/auth/cognito'), confirmSignUp: jest.fn(async () => {}) }));
jest.mock('@/auth/session', () => ({ restoreSession: jest.fn() }));
const mockSetAuth = jest.fn();
const mockLogIn = jest.fn();
jest.mock('@/state/store', () => ({
  useStore: () => ({
    auth: { status: 'signedOut', email: 'b@example.test', pendingPassword: 'secret-pass' },
    setAuth: mockSetAuth,
    logIn: mockLogIn,
    checkAccount: jest.fn(async () => {}),
    setReplacePlan: jest.fn(),
  }),
}));

// Logging in after the code: Cognito unreachable, or offline for /me, with this phone's saved login being `saved`'s.
test.each([
  ['her own login (offline for /me) goes on to onboarding', 'b@example.test', true],
  ["someone else's login left on the phone doesn't sign her in", 'a@example.test', false],
])('offline after confirming the sign-up: %s', async (_case, saved, signedIn) => {
  jest.clearAllMocks();
  mockLogIn.mockRejectedValueOnce(new AuthError('offline', OFFLINE_MESSAGE));
  jest.mocked(restoreSession).mockResolvedValueOnce({ email: saved });
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(<Verify />);
  });

  await act(async () => tree.root.findByProps({ label: 'Verify' }).props.onPress());

  expect(mockLogIn).toHaveBeenCalledWith('b@example.test', 'secret-pass', { keepLoginOffline: true });
  expect(mockSetAuth).toHaveBeenCalledTimes(signedIn ? 1 : 0);
  expect(mockReplace).toHaveBeenCalledTimes(signedIn ? 1 : 0);
  if (signedIn) expect(mockReplace).toHaveBeenCalledWith('/onboarding');
  act(() => tree.unmount());
});
